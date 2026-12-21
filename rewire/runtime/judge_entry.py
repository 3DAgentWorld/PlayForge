import base64
import hashlib
import importlib
import io
import json
import math
import os
from pathlib import Path
import shutil
import requests
from PIL import Image
from common import save,output_limit
from recovery import file_lock, freeze_project, read_json, RecoveryBlocked
from gamecraft_bench.verifier.judges.base import MultimodalJudge, JudgeResponse, JudgeError
from gamecraft_bench.verifier.judges._common import SYSTEM_INSTRUCTION, build_user_prompt, parse_judge_json
from gamecraft_bench.verifier.judges.openai_gpt import _select_frames
from gamecraft_bench.verifier.replay import ReplayResult, ReplayError
from input_compat import validate_trace_fields


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def transient_multimodal_download_error(response):
    if response is None or response.status_code!=400:return False
    try:error=response.json().get('error',{})
    except (ValueError,AttributeError):return False
    return (isinstance(error,dict) and error.get('code')=='invalid_parameter_error'
            and error.get('message')=='Download multimodal file timed out')


class ReplayCache:
    def __init__(self,root,artifact):
        self.root=Path(root);self.artifact=artifact

    def install(self,module):
        if hasattr(module,'_run_build_check'):
            original_build=module._run_build_check
            def build(spec,output_dir):
                record=self.root/'builds'/(digest([self.artifact,spec])+'.json')
                cached=read_json(record)
                if cached:
                    (Path(output_dir)/'build.log').write_text(cached['log'])
                    return cached['ok'],cached['log']
                ok,log=original_build(spec,output_dir)
                if 'could not run:' in log:raise RuntimeError('Build infrastructure failure: '+log[:300])
                save(record,{'ok':ok,'log':log})
                return ok,log
            module._run_build_check=build
        original=module.replay_trace
        def replay(**kwargs):
            trace=Path(kwargs['trace_path'])
            try:
                obj=json.loads(trace.read_text())
                validate_trace_fields(obj)
            except (ValueError,KeyError,TypeError) as exc:
                raise ReplayError('invalid input trace: '+str(exc)) from exc
            key=digest({'artifact':self.artifact,'trace_name':trace.name,'trace':obj,
                'settings':{k:v for k,v in kwargs.items() if k in ['fps','viewport','record_size']}})
            folder=self.root/'replays'/key;meta=folder/'complete.json'
            with file_lock(folder/'cache.lock'):
                failed=read_json(folder/'task-failure.json')
                if failed:raise ReplayError(failed['error'])
                saved=read_json(meta)
                if saved:
                    movie=folder/'video.mp4'
                    if not movie.exists() or hashlib.sha256(movie.read_bytes()).hexdigest()!=saved['video_sha256']:
                        raise RuntimeError('Frozen replay missing/corrupt; refusing a new replay draw')
                    output=Path(kwargs['output_mp4']);output.parent.mkdir(parents=True,exist_ok=True)
                    shutil.copy2(movie,output)
                    if kwargs.get('log_dir') and (folder/'logs').exists():
                        shutil.copytree(folder/'logs',kwargs['log_dir'],dirs_exist_ok=True)
                    return ReplayResult(output,saved['duration_seconds'],saved['godot_returncode'])
                try:result=original(**kwargs)
                except ReplayError as exc:
                    text=str(exc).lower()
                    if any(s in text for s in ['xvfb','ffmpeg','required tool','no godot binary',
                            'window did not','could not find','code -9']):
                        raise RuntimeError('Replay infrastructure failure: '+str(exc)) from exc
                    save(folder/'task-failure.json',{'error':str(exc)})
                    raise
                shutil.copy2(result.output_mp4,folder/'video.mp4')
                if kwargs.get('log_dir') and Path(kwargs['log_dir']).exists():
                    shutil.copytree(kwargs['log_dir'],folder/'logs',dirs_exist_ok=True)
                save(meta,{'duration_seconds':result.duration_seconds,
                    'godot_returncode':result.godot_returncode,
                    'video_sha256':hashlib.sha256((folder/'video.mp4').read_bytes()).hexdigest()})
                return result
        module.replay_trace=replay


def parse_response(raw):
    if not raw.lstrip().startswith('event:'):
        return json.loads(raw)
    message, blocks = {}, {}
    for line in raw.splitlines():
        if not line.startswith('data:'): continue
        e = json.loads(line[5:])
        kind = e.get('type')
        if kind == 'message_start': message = e['message']
        elif kind == 'content_block_start': blocks[e['index']] = e['content_block']
        elif kind == 'content_block_delta':
            block = blocks.setdefault(e['index'], {})
            for field in ('text', 'thinking'):
                if field in e['delta']: block[field] = block.get(field, '') + e['delta'][field]
        elif kind == 'message_delta':
            message.update(e.get('delta', {}))
            message['usage'] = {**message.get('usage', {}), **e.get('usage', {})}
        elif kind == 'error': raise ValueError('Provider stream error')
    message['content'] = [blocks[i] for i in sorted(blocks)]
    return message


class DSJudge(MultimodalJudge):
    name = 'ds1017-max-png'
    default_model = 'deepseek-v4.1-flash-1017'

    def __init__(self, *, cache_dir, artifact, **kwargs):
        super().__init__(**kwargs)
        self.cache_dir, self.artifact = Path(cache_dir), artifact

    def score(self, request):
        if not request.frame_paths: raise JudgeError('no sampled frames for demo '+request.demo_id)
        frames = _select_frames(request.frame_paths)
        fingerprint = [(str(p), hashlib.sha256(p.read_bytes()).hexdigest()) for p in frames]
        key = digest({'artifact':self.artifact,'demo':request.demo_id,'frames':fingerprint,
                      'prompt':build_user_prompt(request.requirements),'model':self.model,'protocol':'ds-max-png-v1'})
        folder = self.cache_dir/'judges'/key
        with file_lock(folder/'cache.lock'):
            cached = read_json(folder/'response.json')
            if cached: return JudgeResponse(scores=cached['scores'],rationales=cached['rationales'],raw=cached['raw'])
            content = [{'type':'text','text':f'The next {len(frames)} images are PNG frames sampled in temporal order from one playthrough of a Godot 2D game.'}]
            for index, p in enumerate(frames, 1):
                content += [{'type':'image','source':{'type':'base64','media_type':'image/png',
                             'data':base64.b64encode(p.read_bytes()).decode()}},
                            {'type':'text','text':f'(frame {index}/{len(frames)})'}]
            content.append({'type':'text','text':build_user_prompt(request.requirements)})
            payload = {'model':self.model,'max_tokens':32000,'thinking':{'type':'enabled'},
                       'output_config':{'effort':'max'},'system':SYSTEM_INSTRUCTION,
                       'messages':[{'role':'user','content':content}],'stream':False}
            save(folder/'evidence.json',{'frames':fingerprint,'payload_sha256':digest(payload)})
            try:
                raw_path = folder/'unparsed-response.txt'
                if not raw_path.exists():
                    session=requests.Session();session.trust_env=False
                    response=session.post(os.environ['EVAL_GATEWAY']+'/apps/anthropic/v1/messages',
                        json=payload,headers={'X-Experiment-Phase':'judge'},timeout=(15,1500))
                    response.raise_for_status()
                    temp=folder/'unparsed-response.tmp';temp.write_text(response.text);temp.replace(raw_path)
                data=parse_response(raw_path.read_text())
                if data.get('model')!=self.model or data.get('stop_reason')!='end_turn':
                    raise ValueError('Judge response model mismatch or truncation')
                actual_thinking=any(b.get('type')=='thinking' and b.get('thinking') for b in data.get('content',[]))
                if not actual_thinking: raise ValueError('Judge did not return thinking')
                raw=''.join(b.get('text','') for b in data['content'] if b.get('type')=='text')
                obj=json.loads(raw[raw.find('{'):raw.rfind('}')+1])
                for req in request.requirements:
                    value=obj['scores'][req.id]
                    if isinstance(value,bool) or not isinstance(value,(float,int)) or not math.isfinite(value) or not 0<=value<=1:
                        raise ValueError('Invalid judge score')
                scores,reasons=parse_judge_json(raw,request.requirements)
                save(folder/'response.json',{'scores':scores,'rationales':reasons,'raw':raw,
                    'payload_sha256':digest(payload),'usage':data.get('usage'),
                    'response_model':data['model'],'actual_thinking':True})
                return JudgeResponse(scores=scores,rationales=reasons,raw=raw)
            except Exception as exc:
                import time
                if (folder/'unparsed-response.txt').exists():
                    (folder/'unparsed-response.txt').rename(folder/f'invalid-response-{time.time_ns()}.txt')
                save(folder/'last-error.json',{'type':type(exc).__name__,'message':str(exc)[:400]})
                if isinstance(exc,requests.HTTPError) and exc.response is not None and exc.response.status_code in [400,401,403,404,422] and not transient_multimodal_download_error(exc.response):
                    save(self.cache_dir.parent/'evaluation-blocked.json',{'error':'Permanent judge HTTP error','status':exc.response.status_code})
                    raise RecoveryBlocked('Permanent judge HTTP error') from exc
                raise JudgeError(str(exc)[:400]) from exc


def main():
    import subprocess
    from recovery import project_fingerprint
    project=Path('/workspace/game')
    before=project_fingerprint(project)['sha256']
    if (project/'project.godot').exists() and not Path('/control/imported.json').exists():
        imported=subprocess.run(['godot','--headless','--editor','--path',str(project),'--import','--quit'],
            stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=180)
        Path('/logs/import.log').write_text(imported.stdout)
        if project_fingerprint(project)['sha256']!=before: raise RuntimeError('Import changed authored source')
        save('/control/imported.json',{'returncode':imported.returncode,'authored_sha256':before})
    artifact=freeze_project(project,Path('/control/frozen-artifact.json'))
    module=importlib.import_module('gamecraft_bench.verifier.score')
    cache=Path('/logs/evaluation-cache')
    ReplayCache(cache,artifact).install(module)
    result=module.score_project(project_dir=project,rubric_path=Path('/tests/rubric.json'),
        output_dir=Path('/logs/verifier'),judge=DSJudge(cache_dir=cache,artifact=artifact))
    print(json.dumps({'reward':result.reward,'build_ok':result.build_ok,'errors':result.errors}))


if __name__=='__main__': main()

