import asyncio
import hashlib
import json
import random
import re
import time
import uuid
import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from common import ROOT, BASE, PORT, MODELS, JUDGE, api_key, save, output_limit, PROTOCOL, TOP_ROOT
from recovery import read_json
from access_gate import held, trip
from input_compat import pad_small_images, event_metadata
from client_liveness import acquire_for_client

app=FastAPI()
dispatch=read_json(TOP_ROOT/'dispatch.json')
CONCURRENCY=int(dispatch.get('api_requests',dispatch.get('workers',16)))
if CONCURRENCY<1:raise ValueError('API concurrency must be positive')
POOL_LIMITS=httpx.Limits(max_connections=2*CONCURRENCY,max_keepalive_connections=CONCURRENCY,keepalive_expiry=120)
transport=httpx.AsyncHTTPTransport(retries=0,limits=POOL_LIMITS)
class DirectProviderBackend:
    def __init__(self,backend):self.backend=backend
    async def connect_tcp(self,host,port,timeout=None,local_address=None,socket_options=None):
        routing=read_json(TOP_ROOT/'endpoint-routing.json')
        target=routing.get('connect_ip') if host=='token-plan.ap-southeast-1.maas.aliyuncs.com' else None
        return await self.backend.connect_tcp(host=target or host,port=port,timeout=timeout,
            local_address=local_address,socket_options=socket_options)
    async def connect_unix_socket(self,*args,**kwargs):return await self.backend.connect_unix_socket(*args,**kwargs)
    async def sleep(self,seconds):return await self.backend.sleep(seconds)
transport._pool._network_backend=DirectProviderBackend(transport._pool._network_backend)
client=httpx.AsyncClient(trust_env=False,timeout=httpx.Timeout(600,connect=30,write=45),
    limits=POOL_LIMITS,transport=transport)
LOCKS={}
SLOTS=asyncio.Semaphore(CONCURRENCY)
ACTIVE=0
WAITING_LOCK=0
WAITING_SLOT=0
RETRY_STATUSES={408,429,500,502,503,504}


def ledger(namespace,run,data):
    data['recorded_at']=time.time();data['transport']='direct'
    folder=TOP_ROOT/'samples'/namespace/'runs'/run;folder.mkdir(parents=True,exist_ok=True)
    with (folder/'api-usage.jsonl').open('a') as stream:
        stream.write(json.dumps(data,ensure_ascii=False)+'\n')


def retry_wait(attempt,header=None):
    try:return min(60,max(0,float(header)))
    except (TypeError,ValueError):return min(30,2**attempt)+random.uniform(0,1)


@app.get('/health')
def health():return {'status':'ok','proxy':False,'recovery_version':7,'protocol':PROTOCOL,'experiment_root':str(TOP_ROOT),'active':ACTIVE,'waiting_for_lock':WAITING_LOCK,'waiting_for_slot':WAITING_SLOT,'limit':CONCURRENCY,'provider_hold':held()}


@app.post('/{namespace}/{run}/{route:path}')
async def forward(namespace:str,run:str,route:str,request:Request):
    global ACTIVE,WAITING_LOCK,WAITING_SLOT
    if not re.fullmatch(r"(?:qwen|ds1017|astra)-[a-z0-9_-]+",namespace):
        return JSONResponse({"error":"bad namespace"},400)
    if not re.fullmatch(r'(qwen|ds1017|astra)--[a-z0-9_-]+',run):
        return JSONResponse({'error':'bad run id'},400)
    if route not in ['apps/anthropic/v1/messages','compatible-mode/v1/chat/completions']:
        return JSONResponse({'error':'unsupported route'},404)
    body=await request.json();model=body.get('model','').removesuffix('[1m]')
    if model not in set(MODELS.values())|{JUDGE}:
        return JSONResponse({'error':'unsupported model'},400)
    body['model']=model
    requested_max_tokens=body.get('max_tokens')
    phase=request.headers.get('x-experiment-phase') or ('solver' if body.get('stream') else 'classifier_or_judge')
    effective_max_tokens=32000 if phase=='judge' else output_limit(model,'solver' if route.startswith('apps/anthropic/') else 'chat')
    body['max_tokens']=effective_max_tokens
    thinking=body.get('thinking')
    if isinstance(thinking,dict) and thinking.get('type')=='enabled' and 'budget_tokens' in thinking:
        thinking['budget_tokens']=effective_max_tokens-1
    image_padding=pad_small_images(body) if route.startswith('apps/anthropic/') else []
    key=hashlib.sha256(json.dumps([route,body],sort_keys=True,separators=(',',':')).encode()).hexdigest()
    phase=request.headers.get('x-experiment-phase') or ('solver' if body.get('stream') else 'classifier_or_judge')
    rid=uuid.uuid4().hex;started=time.time();start=time.monotonic()
    folder=TOP_ROOT/'samples'/namespace/'runs'/run/'logs/api-response-cache';cache=folder/(key+'.json')
    is_solver=body.get('stream') and route.startswith('apps/anthropic/')
    json_solver=(not body.get('stream') and phase=='solver'
                 and route=='compatible-mode/v1/chat/completions')
    lock=LOCKS.setdefault((namespace,run,key),asyncio.Lock())
    handed_to_stream=False;upstream=None;slot=False;lock_acquired=False;upstream_started=None
    def record(**values):
        ledger(namespace,run,{'id':rid,'request_hash':key,'model':model,'stage':route,'phase':phase,
            'started_at':started,'seconds':time.monotonic()-start,
            'requested_max_tokens':requested_max_tokens,'effective_max_tokens':effective_max_tokens,
            'thinking_config':body.get('thinking'),'output_config':body.get('output_config'),
            'image_compatibility':'minimum11-padding-v1','image_padding':image_padding,
            'protocol':PROTOCOL,'namespace':namespace,'direct_routing':read_json(TOP_ROOT/'endpoint-routing.json'),
            'queue_seconds':(upstream_started if upstream_started is not None else time.monotonic())-start,
            'upstream_seconds':time.monotonic()-upstream_started if upstream_started is not None else None,**values})
    try:
        WAITING_LOCK+=1
        try:lock_acquired=await acquire_for_client(lock,request)
        finally:WAITING_LOCK-=1
        if not lock_acquired:
            record(status='client_disconnected',usage=None,upstream_request=False,waiting_for='request_lock')
            return Response(status_code=499)
        cached=read_json(cache) if is_solver or json_solver else {}
        if cached:
            record(status=200,cache_hit=True,usage={},terminal=True,upstream_request=False,
                   original_response_id=cached.get('response_id'))
            if is_solver:return Response(cached['sse'],media_type='text/event-stream')
            return Response(cached['raw_json'],media_type='application/json')
        if held():
            record(status='provider_hold',usage=None,upstream_request=False)
            return JSONResponse({'error':{'type':'api_error','message':'Provider access is on hold; preserve this session until access is restored.'}},503,headers={'Retry-After':'60'})
        WAITING_SLOT+=1
        try:slot=await acquire_for_client(SLOTS,request)
        finally:WAITING_SLOT-=1
        if not slot:
            record(status='client_disconnected',usage=None,upstream_request=False,waiting_for='api_slot')
            return Response(status_code=499)
        ACTIVE+=1
        provider_key=api_key()
        headers={'Authorization':'Bearer '+provider_key,'Content-Type':'application/json','anthropic-version':'2023-06-01'}
        upstream_started=time.monotonic()
        for attempt in range(4):
            if held():
                record(status='provider_hold',usage=None,upstream_request=False)
                return JSONResponse({'error':{'type':'api_error','message':'Provider access is on hold; preserve this session until access is restored.'}},503,headers={'Retry-After':'60'})
            try:
                async with asyncio.timeout(None):
                    req=client.build_request('POST',BASE+'/'+route,json=body,headers=headers)
                    upstream=await client.send(req,stream=True)
                    status=upstream.status_code
                    if status in RETRY_STATUSES:
                        raw=await upstream.aread()
                        error=raw.decode(errors='replace')[:1000].replace(provider_key,'[REDACTED]')
                        retry_after=upstream.headers.get('retry-after')
                        record(attempt=attempt,status=status,usage=None,error=error)
                        denied=trip(status,error,model=model,run=namespace+'/'+run)
                        await upstream.aclose();upstream=None
                        if denied:
                            return Response(raw,status_code=status,media_type='application/json')
                        if attempt<3:await asyncio.sleep(retry_wait(attempt,retry_after))
                        continue
                    if status>=400:
                        raw=await upstream.aread()
                        error=raw.decode(errors='replace')[:1000].replace(provider_key,'[REDACTED]')
                        record(attempt=attempt,status=status,usage=None,error=error)
                        trip(status,error,model=model,run=namespace+'/'+run)
                        await upstream.aclose();upstream=None
                        return Response(raw,status_code=status,media_type='application/json')
                    if not body.get('stream'):
                        raw=await upstream.aread()
                        data=json.loads(raw)
                        if json_solver and data.get('choices') and not data.get('error'):
                            save(cache,{'raw_json':raw.decode('utf-8'),'usage':data.get('usage',{}),
                                        'returned_model':data.get('model'),'response_id':rid})
                        record(attempt=attempt,status=status,returned_model=data.get('model'),usage=data.get('usage',{}))
                        await upstream.aclose();upstream=None
                        return Response(raw,media_type='application/json')
                    break
            except (httpx.TransportError,TimeoutError,ValueError) as exc:
                if upstream is not None:await upstream.aclose();upstream=None
                record(attempt=attempt,status=type(exc).__name__,usage=None)
                if attempt<3:await asyncio.sleep(retry_wait(attempt))
        if upstream is None:
            return JSONResponse({'error':{'type':'api_error','message':'Direct upstream retries exhausted'}},502)
        response=upstream
        async def stream():
            global ACTIVE
            usage={};returned_model=None;terminal=False;error=None;chunks=[];stop_reason=None
            try:
                async with asyncio.timeout(None):
                    async for line in response.aiter_lines():
                        if line.startswith('data:'):
                            try:
                                data=json.loads(line[5:])
                                meta=event_metadata(data)
                                usage.update(meta['usage'])
                                returned_model=meta['model'] or returned_model
                                stop_reason=meta['stop_reason'] or stop_reason
                                terminal |= meta['terminal']
                            except ValueError:pass
                        chunks.append(line+'\n')
                        if terminal and is_solver:
                            save(cache,{'sse':''.join(chunks)+'\n','usage':usage,'returned_model':returned_model})
                        yield line+'\n'
                    if not terminal:raise httpx.ReadError('Stream ended without message_stop')
            except asyncio.CancelledError:
                error='client_disconnected';raise
            except (httpx.TransportError,TimeoutError) as exc:
                error=type(exc).__name__
                yield 'event: error\ndata: '+json.dumps({'type':'error','error':{
                    'type':'api_error','message':'Interrupted upstream stream; resume the same session'}})+'\n\n'
            finally:
                await response.aclose()
                record(status=200,usage=usage,returned_model=returned_model,terminal=terminal,
                    stop_reason=stop_reason,stream_error=error)
                ACTIVE-=1;SLOTS.release()
                lock.release()
        handed_to_stream=True
        return StreamingResponse(stream(),media_type='text/event-stream')
    finally:
        if not handed_to_stream:
            if upstream is not None:await upstream.aclose()
            if slot:ACTIVE-=1;SLOTS.release()
            if lock_acquired:lock.release()


if __name__=='__main__':
    import uvicorn
    uvicorn.run(app,host='127.0.0.1',port=PORT,access_log=False)
