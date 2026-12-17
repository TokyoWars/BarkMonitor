"""Stage 2: exclusive, bounded, original-PCM clips for v0.5-only strong windows."""
import datetime as dt
import hashlib
import io
import math
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import wave

SA_RATE = 48000
SA_FRAMES = 4*SA_RATE
SA_BUDGET = 1024**3
SA_RESERVE = 20*1024**3
SA_RUN = re.compile(r'\d{8}T\d{6}Z-[0-9a-f]{8}\Z')
SA_NAME = re.compile(r'shadow-\d+-\d+\.wav\Z')


def sa_dir(parent, name):
    try:os.mkdir(name,mode=0o700,dir_fd=parent)
    except FileExistsError:pass
    return os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent)


def sa_usage(runs,day):
    # Use current UTC write day, not potentially discontinuous sample clock.
    used=0
    for r in runs.iterdir():
        if not SA_RUN.fullmatch(r.name):continue
        if r.is_symlink():raise ValueError('Symlink run')
        d=r/'shadow-audio'/day
        if (r/'shadow-audio').is_symlink() or d.is_symlink():raise ValueError('Symlink shadow audio directory')
        if not d.exists():continue
        for p in d.iterdir():
            # Interrupted temporary writes count toward the budget too.
            s=p.lstat()
            if not stat.S_ISREG(s.st_mode):raise ValueError('Unsafe shadow audio entry')
            used+=s.st_size
    return used


class ShadowAudio:
    def __init__(self,run,budget=SA_BUDGET,reserve=SA_RESERVE,free=None,clock=None):
        self.run=Path(run);self.budget=budget;self.reserve=reserve;self.free=free or (lambda:shutil.disk_usage(self.run).free);self.clock=clock or (lambda:dt.datetime.now(dt.timezone.utc));self.day=None;self.used=0
        self.saved=0;self.missing=0;self.bytes=0
    def save(self,pcm,segment,end,anchor):
        """Called only on the existing bounded shadow worker, never on capture thread."""
        try:
            if not SA_RUN.fullmatch(self.run.name) or self.run.parent.name!='runs' or self.run.is_symlink() or self.run.parent.is_symlink():raise ValueError('Unsafe run path')
            if type(segment) is not int or segment<0 or type(end) is not int or end<SA_FRAMES or end%96000 or not math.isfinite(anchor) or len(pcm)!=2*SA_FRAMES:raise ValueError('Invalid PCM coverage')
            t=self.clock()
            if t.tzinfo is None:raise ValueError('UTC clock required')
            day=t.astimezone(dt.timezone.utc).date().isoformat()
            if day!=self.day:
                self.used=sa_usage(self.run.parent,day);self.day=day
            buf=io.BytesIO()
            with wave.open(buf,'wb') as w:
                w.setnchannels(1);w.setsampwidth(2);w.setframerate(SA_RATE);w.writeframes(pcm)
            data=buf.getvalue()
            if self.used+len(data)>self.budget:raise ValueError('shadow_audio_daily_budget')
            if self.free()-len(data)<self.reserve:raise ValueError('shadow_audio_free_space_reserve')
            filename=f'shadow-{segment}-{end}.wav'
            root=os.open(self.run,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            try:
                ad=sa_dir(root,'shadow-audio')
                try:
                    dd=sa_dir(ad,day)
                    try:
                        # Exclusive create: no existing evidence can be overwritten.
                        fd=os.open(filename,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=dd)
                        self.used+=len(data) # conservative reservation even on partial write
                        with os.fdopen(fd,'wb') as f:f.write(data);f.flush();os.fsync(f.fileno())
                        # A link is emitted only after the complete file is durable.
                        os.fsync(dd)
                    finally:os.close(dd)
                finally:os.close(ad)
            finally:os.close(root)
            self.saved+=1;self.bytes+=len(data)
            return {'path':f'shadow-audio/{day}/{filename}','sha256':hashlib.sha256(data).hexdigest(),'start':anchor+(end-SA_FRAMES)/SA_RATE,'end':anchor+end/SA_RATE,'bytes':len(data),'frames':SA_FRAMES}
        except (OSError,ValueError,TypeError,OverflowError) as exc:
            self.missing+=1
            return {'error':str(exc)[:200]}
