"""Local synthetic host-runner timeout check. Never creates a container or calls a model."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

def main():
    source=Path(sys.argv[1]).resolve(strict=True); original=Path(sys.argv[2]).resolve(strict=True)
    sys.path.insert(0,str(original))
    import model_launch,launch
    uid='b'*64; model='offline-stdin-audit'
    with TemporaryDirectory() as temp:
        out=Path(temp)/'dummy';out.mkdir()
        cmd=['-I','/native/condition.py','--framework','F1','--task-id','RB-PAY-004','--strategy','b0','--condition','control','--seed','42','--scope','main','--image-id',launch.IMAGE,'--model',model,'--audit-stdin']
        cfg={'Id':uid,'Config':{'Entrypoint':['/usr/local/bin/python'],'User':'999:999','Cmd':cmd,'OpenStdin':True,'Tty':False},
             'HostConfig':{'NanoCpus':1000000000,'Memory':1073741824,'NetworkMode':'none','ReadonlyRootfs':True,'CapDrop':['ALL'],'SecurityOpt':['no-new-privileges']},
             'Mounts':[{'Type':'bind','Destination':'/original','Source':str(source),'RW':False},{'Type':'bind','Destination':'/native/condition.py','Source':str(original/'condition.py'),'RW':False}]}
        def fake_run(*commands,**kw):
            if commands[:2]==('docker','inspect'):return json.dumps([cfg])
            assert commands==('docker','start','--attach','--interactive',uid) and kw['timeout']==1800
            raise subprocess.TimeoutExpired(commands,kw['timeout'],output=b'synthetic-private-content')
        def start():
            launch.run('docker','inspect',uid)
            launch.run('docker','start','--attach','--interactive',uid,timeout=600,input='synthetic-private-content')
        args=['model_launch.py','--source',str(source),'--output',str(out),'--framework','F1','--scope','main','--seed','42','--task-id','RB-PAY-004','--strategy','b0','--condition','control','--model',model,'--audit-stdin']
        with patch.object(sys,'argv',args), patch.object(launch,'main',start), patch.object(launch,'run',fake_run):
            try:model_launch.main()
            except RuntimeError as ex:
                assert '1800-second' in str(ex) and 'synthetic-private-content' not in str(ex)
            else:raise AssertionError('timeout incorrectly accepted')
        receipt=(out/'model-timeout.json').read_text();value=json.loads(receipt)
        assert 'synthetic-private-content' not in receipt and value['scored'] is False
        assert value['execution_boundary']['outcome']=='timeout' and value['execution_boundary']['timeout_sec']==1800
        assert list(out.iterdir())==[out/'model-timeout.json']
        print('PASS synthetic timeout used 1800 seconds, recorded an unscored failure and discarded private exception output.')
if __name__=='__main__':main()
