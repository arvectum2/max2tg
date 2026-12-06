"""Synthetic pixel geometry and actual transcoding; no provider calls."""
import subprocess
from pathlib import Path
from fractions import Fraction
import pytest
from app.video_compress import FFMPEG,FFPROBE,compress_mp4,_info

REAL=pytest.mark.skipif(not Path(FFMPEG).is_file() or not Path(FFPROBE).is_file(),reason='FFmpeg missing')

def ff(*args):
    subprocess.run([FFMPEG,'-nostdin','-hide_banner','-loglevel','error','-y',*map(str,args)],check=True,timeout=25)

def sample(path,wh,sar='1/1',rotation=0):
    ff('-f','lavfi','-i','testsrc2=s='+wh+':r=5','-t','1','-vf','setsar='+sar,'-c:v','libx264','-threads','2','-pix_fmt','yuv420p',path)
    if not rotation:return path
    out=path.with_name('rotated.mp4')
    helptext=subprocess.run([FFMPEG,'-hide_banner','-h','full'],capture_output=True,text=True,check=True,timeout=10).stdout
    if '-display_rotation' in helptext:
        ff('-display_rotation:v:0',rotation,'-i',path,'-c','copy',out)
    else:
        ff('-i',path,'-c','copy','-metadata:s:v:0','rotate='+str(rotation),out)
    return out

@REAL
@pytest.mark.parametrize('wh,sar,rotation,expected',[
    ('1080x1920','1/1',0,(720,1280)),
    ('720x1280','1/1',0,(720,1280)),
    ('1920x1080','1/1',0,(1280,720)),
    ('640x640','1/1',0,(640,640)),
    ('1920x1080','1/1',90,(720,1280)),
    ('1920x1080','1/1',-90,(720,1280)),
    ('640x360','1/1',180,(640,360)),
    ('720x1280','2/1',0,(810,720)),
    ('1280x720','1/2',0,(640,720)),
    ('360x640','1/1',0,(360,640)),
])
async def test_transcode_display_geometry(tmp_path,wh,sar,rotation,expected):
    src=sample(tmp_path/'source.mp4',wh,sar,rotation)
    before=await _info(src)
    # Inspect actual input rotation with ffprobe: do not trust remux arguments.
    if rotation:
        import json
        probe=json.loads(subprocess.check_output([FFPROBE,'-v','error','-select_streams','v:0','-show_entries','stream_side_data=rotation','-of','json',str(src)],timeout=10))
        assert probe['streams'][0]['side_data_list'][0]['rotation']%360==rotation%360
    data=await compress_mp4(src.read_bytes(),target=450*1024)
    assert data and len(data)<=450*1024
    dst=tmp_path/'output.mp4';dst.write_bytes(data)
    after=await _info(dst);v=after[1]
    assert (v['width'],v['height'])==expected
    assert v['sample_aspect_ratio']=='1:1'
    assert all(s.get('rotation',0)%360==0 for s in v.get('side_data_list',[]))
    w,h=map(int,wh.split('x'));dar=Fraction(w,h)*Fraction(sar)
    if rotation%180:dar=1/dar
    assert abs(Fraction(v['width'],v['height'])/dar-1)<=Fraction(1,100)
    assert abs(after[0]-before[0])<=.3

def test_unrepresentable_or_invalid_geometry_rejected():
    from app.video_compress import _target_geometry
    for v in ({'width':0,'height':100},{'width':True,'height':100},
              {'width':3,'height':1000},{'width':100,'height':100,'sample_aspect_ratio':'0:0'},
              {'width':100,'height':100,'side_data_list':[{'rotation':45}]}):
        with pytest.raises((ValueError,ZeroDivisionError)):_target_geometry(v)

@REAL
async def test_original_small_video_bytes_unchanged(tmp_path):
    from app.video_resolver import download_resolved_video
    from unittest.mock import AsyncMock
    from types import SimpleNamespace
    p=sample(tmp_path/'source.mp4','720x1280')
    data=p.read_bytes()
    client=SimpleNamespace(download_file=AsyncMock(return_value=data))
    assert await download_resolved_video(client,{'MP4_720':'https://maxvd1.okcdn.ru/video?id=1'})==data
    client.download_file.assert_awaited_once()

@REAL
async def test_oversized_resolver_upload_geometry_and_original_receipt(tmp_path,monkeypatch):
    from app import video_resolver as v
    from tests.test_outbox import fixture,event
    from unittest.mock import AsyncMock
    from types import SimpleNamespace
    p=sample(tmp_path/'source.mp4','720x1280')
    data=p.read_bytes()
    # Synthetic lowered upload limit routes actual original bytes through real
    # compression; the pre-existing >50 MiB regression separately checks cap.
    monkeypatch.setattr(v,'UPLOAD_CAP',len(data)-1)
    client,sender,store,db=fixture(tmp_path)
    try:
        m=event('127','video');m.attaches=[{'_type':'VIDEO','videoId':456,'token':'test-token'}]
        client.cmd=AsyncMock(return_value={'MP4_720':'https://maxvd1.okcdn.ru/video?id=1'})
        client.download_file=AsyncMock(side_effect=[None,data])
        sender._bot.send_video=AsyncMock(return_value=SimpleNamespace(message_id=802))
        await client._on_message_cb(m)
        sender._bot.send_video.assert_awaited_once()
        upload=sender._bot.send_video.await_args.kwargs['video'].input_file_content
        dst=tmp_path/'uploaded.mp4';dst.write_bytes(upload)
        out=(await _info(dst))[1]
        assert (out['width'],out['height'],out['sample_aspect_ratio'])==(720,1280,'1:1')
        assert db.job(db.job_key(42,'127'))['status']=='SENT'
        assert store.tg_for_max_message(42,'127')==802
        await client._on_message_cb(m)
        sender._bot.send_video.assert_awaited_once()
    finally:db.close()
