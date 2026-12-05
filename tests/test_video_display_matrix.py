"""Exact AVDisplayMatrix admission, synthetic data only."""
import pytest
from pathlib import Path
from app import video_compress as vc

IDENTITY=(65536,0,0,0,65536,0,0,0,1073741824)
R90=(0,-65536,0,65536,0,0,0,0,1073741824)

def matrix(values,angle=0):
    raw='\n'+''.join(f'{i:08x}: '+ ' '.join(str(v) for v in values[i*3:i*3+3])+'\n' for i in range(3))
    return {'side_data_type':'Display Matrix','displaymatrix':raw,'rotation':angle}

@pytest.mark.parametrize('values,angle,expected',[
    (IDENTITY,0,0),(R90,90,90),
    ((-65536,0,0,0,-65536,0,0,0,1073741824),-180,180),
    ((0,65536,0,-65536,0,0,0,0,1073741824),-90,270),
])
def test_exact_cardinal(values,angle,expected):
    assert vc._rotation({'side_data_list':[matrix(values,angle)]})==expected

@pytest.mark.parametrize('index,value',[(0,1),(1,-65535),(2,1),(3,65535),(4,-1),(5,1),(6,1),(7,1),(8,1073741823)])
def test_one_unit_matrix_difference_rejected(index,value):
    vals=list(R90);vals[index]=value
    with pytest.raises(ValueError):vc._rotation({'side_data_list':[matrix(vals,90)]})

@pytest.mark.parametrize('sides',[
    [matrix((-65536,0,0,0,65536,0,0,0,1073741824))],
    [matrix((131072,0,0,0,131072,0,0,0,1073741824))],
    [matrix(R90,0)], [matrix(R90,90.0)], [matrix(R90,True)],
    [{'side_data_type':'Display Matrix','rotation':0}],
    [{'side_data_type':'Display Matrix','displaymatrix':'','rotation':0}],
    [matrix(IDENTITY),matrix(IDENTITY)],
    [matrix(IDENTITY)|{'side_data_type':'Other'}],
    [matrix(IDENTITY)|{'displaymatrix':'00000000: 65536 0 0\n00000000: 0 65536 0\n00000002: 0 0 1073741824'}],
    [matrix(IDENTITY)|{'displaymatrix':'00000000: 65536 0 0\n00000001: 0 65536 0\n00000002: 0 0 1073741824\nextra'}],
    None, {}, [None],
])
def test_unverified_transform_rejected(sides):
    with pytest.raises(ValueError):vc._rotation({'side_data_list':sides})

def test_other_side_data_is_not_rotation():
    assert vc._rotation({'side_data_list':[{'side_data_type':'Mastering display metadata'}]})==0

async def test_nonidentity_output_matrix_rejected(monkeypatch):
    async def info(path):
        video={'width':640,'height':360,'codec_name':'h264','sample_aspect_ratio':'1:1'}
        if Path(path).name=='output.mp4':
            video['side_data_list']=[matrix((65533,-571,0,571,65533,0,0,0,1073741824))]
        return 1,video,False
    async def run(args,timeout):
        Path(args[-1]).write_bytes(bytes.fromhex('000000106674797069736f6d00000000'))
        return b''
    monkeypatch.setattr(vc,'_info',info);monkeypatch.setattr(vc,'_run',run)
    assert await vc.compress_mp4(bytes.fromhex('000000106674797069736f6d00000000')) is None
