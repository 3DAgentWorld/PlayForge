import argparse
import json
import subprocess
from pathlib import Path
from replay_public import replay_trace, ReplayError
from input_compat import validate_trace_fields

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--project', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--trace', type=Path)
    args=p.parse_args(); args.out.mkdir(parents=True,exist_ok=True)
    result={'build_ok':False,'num_demos':0,'errors':[], 'media':[]}
    try:
        build=subprocess.run(['godot','--headless','--path',str(args.project),'--import'],
                             stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=120)
        (args.out/'import.log').write_text(build.stdout)
        check=subprocess.run(['godot','--headless','--path',str(args.project),'--quit-after','5'],
                             stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=60)
        (args.out/'build.log').write_text(check.stdout)
        result['build_ok']=check.returncode==0 and 'SCRIPT ERROR' not in check.stdout
    except subprocess.TimeoutExpired:
        result['errors'].append('Godot public build probe timed out')
    traces=[args.trace] if args.trace else sorted((args.project/'demo_outputs').glob('*.json'))[:10]
    for trace in traces:
        folder=args.out/trace.stem;folder.mkdir(exist_ok=True)
        try:
            obj=json.loads(trace.read_text());validate_trace_fields(obj)
            replay=replay_trace(project_dir=args.project,trace_path=trace,
                 output_mp4=folder/'video.mp4',log_dir=folder/'logs')
            result['num_demos']+=1
            result['media'].append({'path':str(folder/'video.mp4'),'kind':'video'})
            subprocess.run(['ffmpeg','-y','-threads','2','-filter_threads','2','-loglevel','error','-i',str(folder/'video.mp4'),
                            '-vf','fps=0.5','-frames:v','10','-threads','2',str(folder/'frame-%03d.png')],check=True,timeout=60)
            for image in sorted(folder.glob('frame-*.png')):
                result['media'].append({'path':str(image),'kind':'screenshot'})
        except (ReplayError,ValueError,KeyError,TypeError) as exc:
            result['errors'].append(trace.name+': '+str(exc))
    (args.out/'public_execution.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result))

if __name__=='__main__':main()
