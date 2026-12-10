#!/usr/bin/env python3
"""Single local research worker. Only executes bundled hash-checked scripts after approval."""
import fcntl,json,os,resource,signal,subprocess,sys,tempfile,time
import research as r
stopping=False
child=None

def stop(sig,frame):
    global stopping
    stopping=True
    if child is not None and child.poll() is None:
        try:os.killpg(child.pid,signal.SIGTERM)
        except ProcessLookupError:pass

def limits(setup=False,episode=False):
    os.nice(10);cap=(2*1024**3 if setup else (32*1024*1024 if episode else 2*1024*1024));resource.setrlimit(resource.RLIMIT_FSIZE,(cap,cap))

def run(job):
    global child
    try:
        p=r.script_for(job['kind'])
        if r.job_hash(job['kind'])!=job['hash']:raise ValueError('Approved script changed')
        with tempfile.TemporaryFile(dir=r.root()) as out,tempfile.TemporaryFile(dir=r.root()) as err:
            # Fixed arguments, no shell, clean environment (no tunnel secrets).
            env={'HOME':str(r.Path.home()),'PATH':'/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin:/opt/homebrew/bin','PYTHONNOUSERSITE':'1','PYTHONDONTWRITEBYTECODE':'1','LANG':'en_US.UTF-8','OPENBLAS_NUM_THREADS':'2','OMP_NUM_THREADS':'2','MKL_NUM_THREADS':'2','TF_CPP_MIN_LOG_LEVEL':'2','TF_NUM_INTRAOP_THREADS':'2','TF_NUM_INTEROP_THREADS':'1','CUDA_VISIBLE_DEVICES':'-1'}
            env['BARKMONITOR_RESEARCH_ID']=job['id']
            executable=sys.executable
            if job['kind'] in ('yamnet-eval','episode-review'):
                from yamnet_common import selection
                executable=str(selection()[2])
            setup=job['kind']=='yamnet-setup'
            child=subprocess.Popen([executable,str(p)],cwd=str(r.HERE),env=env,stdin=subprocess.DEVNULL,stdout=out,stderr=err,start_new_session=True,preexec_fn=lambda:limits(setup,job['kind']=='episode-review'))
            try:code=child.wait(timeout=2400 if setup else 1800)
            except subprocess.TimeoutExpired:
                try:os.killpg(child.pid,signal.SIGKILL)
                except ProcessLookupError:pass
                child.wait();raise ValueError('Experiment exceeded runtime limit')
            finally:child=None
            if code!=0:
                err.seek(0);print(err.read(8000).decode('utf-8',errors='replace'),flush=True)
                raise ValueError('Experiment exited with code '+str(code)+'; check local worker log')
            out.seek(0);data=json.loads(out.read(1024*1024+1))
            if not isinstance(data,dict) or data.get('experiment')!=({'runtime-check':'runtime-check','context-v02':'context-0.2','yamnet-setup':'yamnet-setup','yamnet-eval':'yamnet-eval','episode-review':'episode-review'}[job['kind']]):raise ValueError('Unexpected report format')
            r.finish(job['id'],data)
    except Exception as e:
        print('Research job failed:',job['id'],str(e)[:200],flush=True)
        r.finish(job['id'],error='Research failed; see local worker log')

def main():
    os.umask(0o077)
    with (r.root()/'worker.lock').open('a') as f:
        try:fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return 73
        signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop);r.interrupt_old()
        while not stopping:
            job=r.claim()
            if job is None:
                import continuous
                job=continuous.claim_if_due()
            if job:run(job)
            else:time.sleep(2)
    return 0
if __name__=='__main__':sys.exit(main())
