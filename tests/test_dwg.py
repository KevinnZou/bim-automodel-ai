import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import ezdxf
import pytest

from bim_automodel import dwg
from bim_automodel.cad import DrawingError
from bim_automodel.common import sha256
from bim_automodel.ingestion import parse_source


@pytest.fixture
def source(tmp_path):
    path=tmp_path/'原始图纸.dwg'
    path.write_bytes(b'AC1024'+bytes(64))
    return path


def fake_converter(monkeypatch, behavior='success'):
    monkeypatch.setattr(dwg,'oda_available',lambda:False)
    monkeypatch.setattr(dwg,'libredwg_executable',lambda:'/test/dwg2dxf')
    def run(command,**kwargs):
        assert kwargs['timeout']<=120 and 'shell' not in kwargs
        if command[-1]=='--version':return SimpleNamespace(stdout='LibreDWG test',stderr='',returncode=0)
        if behavior=='timeout':raise subprocess.TimeoutExpired(command,120)
        if behavior=='success':
            document=ezdxf.new('R2010');document.units=0
            document.modelspace().add_line((0,0),(100,40))
            document.saveas(command[command.index('-o')+1])
        elif behavior=='invalid':Path(command[command.index('-o')+1]).write_text('not DXF')
        return SimpleNamespace(stdout='converter output',stderr='custom object warning',returncode=1 if behavior=='error' else 0)
    monkeypatch.setattr(dwg.subprocess,'run',run)


def test_libredwg_explicit_path_is_authoritative(tmp_path,monkeypatch):
    executable=tmp_path/'dwg2dxf';executable.write_text('test');executable.chmod(0o700)
    monkeypatch.setenv('LIBREDWG_CONVERTER',str(executable))
    assert dwg.libredwg_executable()==str(executable.resolve())
    monkeypatch.setenv('LIBREDWG_CONVERTER',str(tmp_path/'missing'))
    assert dwg.libredwg_executable() is None


def test_missing_converter_is_actionable_and_archived(source,tmp_path,monkeypatch):
    monkeypatch.setattr(dwg,'conversion_capabilities',lambda:dict(available=False,backend=None))
    with pytest.raises(DrawingError) as error:dwg.convert_dwg(source,tmp_path/'out/drawing.dxf')
    assert error.value.code=='DWG_CONVERTER_MISSING'
    assert json.loads((tmp_path/'out/conversion.json').read_text())['error_code']==error.value.code


def test_conversion_checks_output_and_preserves_original(source,tmp_path,monkeypatch):
    fake_converter(monkeypatch)
    original=sha256(source);target=tmp_path/'out/drawing.dxf'
    record=dwg.convert_dwg(source,target)
    assert sha256(source)==original==record['input_sha256']
    assert record['status']=='success' and record['declared_units']==0
    assert record['modelspace_entity_count']==1 and record['output_version']=='r2010'
    assert record['output_sha256']==sha256(target)
    assert (target.parent/'converter.stderr.log').read_text()=='custom object warning'


@pytest.mark.parametrize('behavior,code',[('timeout','DWG_CONVERSION_TIMEOUT'),('error','DWG_CONVERSION_FAILED'),('no_output','DWG_CONVERSION_FAILED'),('invalid','DWG_CONVERSION_FAILED')])
def test_converter_failures_never_report_success(source,tmp_path,monkeypatch,behavior,code):
    fake_converter(monkeypatch,behavior)
    with pytest.raises(DrawingError) as error:dwg.convert_dwg(source,tmp_path/'out/drawing.dxf')
    assert error.value.code==code
    assert json.loads((tmp_path/'out/conversion.json').read_text())['status']=='failed'


def test_unitless_dwg_has_preview_and_continues_with_documented_mm_assumption(source,tmp_path,monkeypatch):
    from PIL import Image,ImageChops
    fake_converter(monkeypatch)
    drawing=parse_source(source,work_dir=tmp_path/'input')
    assert drawing['unit_scale_to_mm']==1 and drawing['unit_assumptions'][0]['source_file']==source.name
    assert drawing['unit_assumptions'][0]['verified'] is False
    folder=tmp_path/'input/converted'
    record=json.loads((folder/'conversion.json').read_text())
    assert record['status']=='success' and record['preview_status']=='success' and record['declared_units']==0
    assert ezdxf.readfile(folder/(source.stem+'.dxf')).units==0
    with Image.open(folder/'source-preview.png') as image:
        assert max(image.size)<=3000
        bounds=ImageChops.difference(image.convert('RGB'),Image.new('RGB',image.size,'white')).getbbox()
        assert bounds and bounds[2]-bounds[0]>.8*image.width and bounds[3]-bounds[1]>.1*image.height
    import pymupdf
    with pymupdf.open(folder/'source-preview.pdf') as document:assert len(document)==1


def test_optional_preview_error_does_not_block_unitless_dwg_processing(source,tmp_path,monkeypatch):
    from bim_automodel import preview
    fake_converter(monkeypatch)
    def fail(*args):raise RuntimeError('render error')
    monkeypatch.setattr(preview,'render_source_preview',fail)
    drawing=parse_source(source,work_dir=tmp_path/'input')
    assert drawing['entities'] and drawing['unit_assumptions'][0]['assumed_unit']=='mm'
    record=json.loads((tmp_path/'input/converted/conversion.json').read_text())
    assert record['status']=='success' and record['preview_status']=='failed'


def test_classroom_retains_readable_partial_dwg_conversion(source,tmp_path,monkeypatch):
    def run(command,**kwargs):
        if command[-1]=='--version':return SimpleNamespace(stdout='LibreDWG test',stderr='',returncode=0)
        document=ezdxf.new('R2010');document.units=4
        document.modelspace().add_line((0,0),(100,40))
        document.saveas(command[command.index('-o')+1])
        return SimpleNamespace(stdout='partial conversion',stderr='unsupported custom data',returncode=1)
    monkeypatch.setattr(dwg,'conversion_capabilities',lambda:dict(available=True,backend='libredwg'))
    monkeypatch.setattr(dwg,'libredwg_executable',lambda:'/test/dwg2dxf')
    monkeypatch.setattr(dwg.subprocess,'run',run)
    record=dwg.convert_dwg(source,tmp_path/'partial/output.dxf',resilient=True)
    assert record['status']=='success' and record['partial_output'] and record['geometry_complete'] is False
    assert record['attempts'][0]['returncode']==1 and any('PARTIAL_RECOVERY' in w for w in record['warnings'])


def test_classroom_retries_dwg_writer_when_first_output_is_unreadable(source,tmp_path,monkeypatch):
    commands=[]
    def run(command,**kwargs):
        if command[-1]=='--version':return SimpleNamespace(stdout='LibreDWG test',stderr='',returncode=0)
        commands.append(command)
        if len(commands)==1:return SimpleNamespace(stdout='',stderr='write failure',returncode=1)
        document=ezdxf.new('R2000');document.modelspace().add_line((0,0),(100,40))
        document.saveas(command[command.index('-o')+1])
        return SimpleNamespace(stdout='recovered',stderr='',returncode=0)
    monkeypatch.setattr(dwg,'conversion_capabilities',lambda:dict(available=True,backend='libredwg'))
    monkeypatch.setattr(dwg,'libredwg_executable',lambda:'/test/dwg2dxf')
    monkeypatch.setattr(dwg.subprocess,'run',run)
    record=dwg.convert_dwg(source,tmp_path/'retry/output.dxf',resilient=True)
    assert record['status']=='success' and len(commands)==2 and commands[1][2]=='r2000'
    assert len(record['attempts'])==2
