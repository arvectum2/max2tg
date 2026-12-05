"""Bounded local transcoding of MAX MP4 files; never upload partial output."""
import asyncio,json,logging,math,tempfile,shutil,re
from pathlib import Path
from fractions import Fraction

log=logging.getLogger(__name__)
UPLOAD_CAP=50*1024*1024
SOURCE_CAP=150*1024*1024
TARGET=45*1024*1024
FFMPEG=shutil.which('ffmpeg') or '/opt/homebrew/bin/ffmpeg'
FFPROBE=shutil.which('ffprobe') or '/opt/homebrew/bin/ffprobe'

async def _run(args,timeout):
    proc=await asyncio.create_subprocess_exec(*args,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
    try:
        out,_=await asyncio.wait_for(proc.communicate(),timeout)
        return out if proc.returncode==0 else None
    finally:
        if proc.returncode is None:
            proc.kill();await proc.wait()

async def _info(path):
    raw=await _run([FFPROBE,'-v','error','-protocol_whitelist','file,pipe','-show_entries','format=duration:stream=codec_type,codec_name,width,height,sample_aspect_ratio:stream_side_data=side_data_type,displaymatrix,rotation','-of','json',str(path)],15)
    if not raw:return None
    j=json.loads(raw);duration=float(j.get('format',{}).get('duration') or 0)
    streams=j.get('streams',[]);video=next((s for s in streams if s.get('codec_type')=='video'),None)
    if not video or not math.isfinite(duration) or not 0<duration<=1800:return None
    return duration,video,any(s.get('codec_type')=='audio' for s in streams)

# FFmpeg AVDisplayMatrix uses signed 16.16 for the top-left 2x2
# and 2.30 for the homogeneous bottom-right coefficient. Support only
# exact pure cardinal rotations; no tolerance, reflection, scale,
# translation, shear or perspective. Reject rather than guess.
_CARDINAL_MATRICES = {
    (65536,0,0,0,65536,0,0,0,1073741824): 0,
    (0,-65536,0,65536,0,0,0,0,1073741824): 90,
    (-65536,0,0,0,-65536,0,0,0,1073741824): 180,
    (0,65536,0,-65536,0,0,0,0,1073741824): 270,
}


def _rotation(video):
    sides=video.get('side_data_list',[])
    if type(sides) is not list or any(type(s) is not dict for s in sides):
        raise ValueError('Invalid video side data')
    matrices=[s for s in sides if s.get('side_data_type')=='Display Matrix'
              or 'displaymatrix' in s or 'rotation' in s]
    if not matrices:return 0
    if len(matrices)!=1:raise ValueError('Ambiguous video display matrix')
    side=matrices[0]
    raw=side.get('displaymatrix')
    angle=side.get('rotation')
    if side.get('side_data_type')!='Display Matrix' or type(raw) is not str or len(raw)>512:
        raise ValueError('Missing video display matrix')
    lines=raw.strip().splitlines()
    if len(lines)!=3:raise ValueError('Malformed video display matrix')
    values=[]
    for i,line in enumerate(lines):
        match=re.fullmatch(f'{i:08x}:[ \t]+(-?[0-9]{{1,10}})[ \t]+(-?[0-9]{{1,10}})[ \t]+(-?[0-9]{{1,10}})[ \t]*',line,re.ASCII)
        if match is None:raise ValueError('Malformed video display matrix')
        values.extend(map(int,match.groups()))
    rotation=_CARDINAL_MATRICES.get(tuple(values))
    if rotation is None or type(angle) is not int or angle%360!=rotation:
        raise ValueError('Unsupported video display transform')
    return rotation


def _display_geometry(video):
    w,h=video.get('width'),video.get('height')
    if type(w) is not int or type(h) is not int or min(w,h)<=0:
        raise ValueError('Invalid video dimensions')
    sar=video.get('sample_aspect_ratio')
    if sar in (None,'N/A','0:1'):
        sar=Fraction(1)
    elif isinstance(sar,str) and len(sar)<=32:
        sar=Fraction(sar.replace(':','/'))
    else:
        raise ValueError('Invalid sample aspect ratio')
    if sar<=0:raise ValueError('Invalid sample aspect ratio')
    rotation=_rotation(video)
    display_w,display_h=Fraction(w)*sar,Fraction(h)
    if rotation in (90,270):display_w,display_h=display_h,display_w
    return display_w,display_h,sar,rotation


def _target_geometry(video):
    w,h,_,_=_display_geometry(video)
    cap_w,cap_h=(1280,720) if w>=h else (720,1280)
    scale=min(Fraction(1),Fraction(cap_w)/w,Fraction(cap_h)/h)
    # Square pixels and even H.264 dimensions; never stretch to fill a box.
    # Rounding is bounded to <2 pixels per axis.
    out_w,out_h=(int(v*scale)//2*2 for v in (w,h))
    if min(out_w,out_h)<2 or abs(Fraction(out_w,out_h)/(w/h)-1)>Fraction(1,100):
        raise ValueError('Aspect ratio cannot be represented within 1 percent')
    return out_w,out_h


async def compress_mp4(data,*,target=TARGET):
    if not isinstance(data,bytes) or not 16<=len(data)<=SOURCE_CAP or data[4:8]!=b'ftyp' or not 65536<=target<=TARGET:return None
    try:
        with tempfile.TemporaryDirectory(prefix='max2tg-transcode-') as d:
            src=Path(d)/'source.mp4';dst=Path(d)/'output.mp4';src.write_bytes(data);src.chmod(0o600)
            info=await _info(src)
            if not info:return None
            duration,video,audio=info
            width,height=_target_geometry(video)
            # Budget for mux overhead and audio; preserve full duration, never -fs.
            audio_rate=64000 if audio else 0
            rate=min(4000000,int(target*8*0.90/duration)-audio_rate)
            if rate<80000:return None
            for factor in (1.0,0.65):
                bitrate=int(rate*factor)
                if bitrate<60000:return None
                args=[FFMPEG,'-nostdin','-hide_banner','-loglevel','error','-y','-protocol_whitelist','file,pipe','-threads','2','-i',str(src),'-map','0:v:0','-map','0:a:0?','-map_metadata','-1','-map_chapters','-1','-vf',f"scale={width}:{height},setsar=1",'-filter_threads','1','-c:v','libx264','-threads','2','-preset','fast','-pix_fmt','yuv420p','-b:v',str(bitrate),'-maxrate',str(bitrate),'-bufsize',str(bitrate*2),'-c:a','aac','-b:a','64k','-movflags','+faststart',str(dst)]
                if await _run(args,120) is None or not dst.exists():continue
                if dst.stat().st_size>target:continue
                result=await _info(dst)
                if not result:continue
                secs,v,has_audio=result
                if abs(secs-duration)>max(0.3,min(1.0,duration*0.02)) or v.get('codec_name')!='h264' or audio!=has_audio:continue
                _,_,sar,rotation=_display_geometry(v)
                if (v.get('width'),v.get('height'))!=(width,height) or sar!=1 or v.get('sample_aspect_ratio')!='1:1' or rotation:
                    continue
                output=dst.read_bytes()
                if output[4:8]==b'ftyp':
                    log.info('MAX video compressed: %d -> %d bytes',len(data),len(output));return output
    except (OSError,ValueError,TypeError,ZeroDivisionError,asyncio.TimeoutError) as exc:
        log.warning('MAX video compression stopped: %s',type(exc).__name__)
    return None
