"""Local DWG conversion discovery and auditable, bounded LibreDWG fallback."""
from __future__ import annotations
import os,platform,re,shutil,subprocess,time
from collections import Counter
from pathlib import Path
import ezdxf
from .cad import DrawingError
from .common import dump_json,sha256


def oda_available():
    from ezdxf.addons import odafc
    configured=os.getenv('ODA_CONVERTER')
    if not configured and platform.system()=='Darwin':
        configured=next((str(p) for root in (Path('/Applications'),Path.home()/'Applications')
            for p in root.glob('ODA*Converter*.app/Contents/MacOS/ODAFileConverter') if p.is_file()),None)
    if configured:
        ezdxf.options.set('odafc-addon','win_exec_path' if os.name=='nt' else 'unix_exec_path',configured)
    return odafc.is_installed()


def libredwg_executable():
    configured=os.getenv('LIBREDWG_CONVERTER')
    # Explicit configuration is authoritative; do not execute a different binary silently.
    candidates=[configured] if configured else [shutil.which('dwg2dxf'),'/opt/homebrew/bin/dwg2dxf','/usr/local/bin/dwg2dxf']
    return next((str(Path(p).resolve()) for p in candidates if p and Path(p).is_file() and os.access(p,os.X_OK)),None)


def conversion_capabilities():
    oda=oda_available();libre=libredwg_executable()
    return dict(available=bool(oda or libre),backend='oda' if oda else ('libredwg' if libre else None),oda_available=oda,libredwg_available=bool(libre))


def convert_dwg(source,destination):
    source,destination=Path(source),Path(destination)
    destination.parent.mkdir(parents=True,exist_ok=True)
    log=dict(source_file=source.name,input_sha256=sha256(source),status='failed',local_only=True)
    started=time.perf_counter()
    try:
        with source.open('rb') as stream:header=stream.read(6)
        if source.stat().st_size<32 or not header.startswith(b'AC10'):
            raise DrawingError('Invalid or incomplete DWG header.',code='DWG_INVALID')
        capabilities=conversion_capabilities();log['backend']=capabilities['backend']
        if not capabilities['available']:
            raise DrawingError('DWG conversion unavailable: install ODA File Converter or GNU LibreDWG (dwg2dxf).',code='DWG_CONVERTER_MISSING')
        if capabilities['backend']=='oda':
            from ezdxf.addons import odafc
            document=odafc.readfile(source,audit=True);document.saveas(destination)
            log['audit_enabled']=True
        else:
            executable=libredwg_executable()
            versions={b'AC1015':'r2000',b'AC1018':'r2004',b'AC1021':'r2007',b'AC1024':'r2010',b'AC1027':'r2013',b'AC1032':'r2018'}
            target=versions.get(header,'r2018')
            command=[executable,'--as',target,'-y','-o',str(destination.resolve()),str(source.resolve())]
            version=subprocess.run([executable,'--version'],capture_output=True,text=True,errors='replace',timeout=10)
            log.update(executable=executable,converter_version=version.stdout.strip()[:300],command=command,output_version=target)
            completed=subprocess.run(command,capture_output=True,text=True,errors='replace',timeout=120)
            (destination.parent/'converter.stdout.log').write_text(completed.stdout,encoding='utf-8')
            (destination.parent/'converter.stderr.log').write_text(completed.stderr,encoding='utf-8')
            log.update(returncode=completed.returncode,stderr_present=bool(completed.stderr.strip()))
            skipped=Counter(re.findall(r'Unhandled Class entity \d+ ([\w_]+)',completed.stderr))
            log['skipped_custom_classes']=dict(skipped)
            log['geometry_complete']=not bool(skipped)
            if completed.returncode!=0:
                raise DrawingError('LibreDWG conversion failed; inspect converter.stderr.log or export a standard DXF in CAD.',code='DWG_CONVERSION_FAILED')
            log['warnings']=['LibreDWG conversion may not preserve all custom/proxy CAD objects; compare converted geometry with the original drawing.']
            if skipped:log['warnings'].append(f'CUSTOM_OBJECTS_SKIPPED: {sum(skipped.values())} custom entities were omitted by DXF conversion; native recovery is required.')
        if not destination.is_file() or destination.stat().st_size==0:
            raise DrawingError('Converter produced no DXF output.',code='DWG_CONVERSION_FAILED')
        # Successful process exit is not enough: verify that ezdxf can open the result.
        document=ezdxf.readfile(destination)
        log.update(status='success',output_file=destination.name,output_sha256=sha256(destination),output_bytes=destination.stat().st_size,
            dxf_version=document.dxfversion,declared_units=int(document.units),modelspace_entity_count=len(document.modelspace()))
        return log
    except subprocess.TimeoutExpired as exc:
        log.update(error_type='TimeoutExpired',error_code='DWG_CONVERSION_TIMEOUT')
        raise DrawingError('Local DWG conversion timed out.',code='DWG_CONVERSION_TIMEOUT') from exc
    except DrawingError as exc:
        log.update(error_type=type(exc).__name__,error_code=exc.code);raise
    except Exception as exc:
        log['error_type']=type(exc).__name__
        raise DrawingError(f'DWG conversion failed: {type(exc).__name__}',code='DWG_CONVERSION_FAILED') from exc
    finally:
        log['elapsed_seconds']=round(time.perf_counter()-started,3)
        dump_json(destination.parent/'conversion.json',log)


_convert_once=convert_dwg


def convert_dwg(source,destination,resilient=False):
    """Strict default; classroom can retain readable partial output or retry writers."""
    if not resilient:return _convert_once(source,destination)
    source,destination=Path(source),Path(destination)
    try:return _convert_once(source,destination)
    except DrawingError as original:
        if original.code in ('DWG_INVALID','DWG_CONVERTER_MISSING'):raise
        log_path=destination.parent/'conversion.json'
        import json
        log=json.loads(log_path.read_text(encoding='utf-8')) if log_path.exists() else {}
        attempts=[dict(backend=log.get('backend'),error_code=original.code,returncode=log.get('returncode'))]
        executable=libredwg_executable()
        commands=[]
        if executable:
            commands.append([executable,'--as','r2000','-y','-o',str(destination.resolve()),str(source.resolve())])
            reader=Path(executable).with_name('dwgread')
            if reader.is_file():commands.append([str(reader),'-O','DXF','-o',str(destination.resolve()),str(source.resolve())])
        def readable():
            try:
                from ezdxf import recover
                doc,auditor=recover.readfile(destination)
                if not len(doc.modelspace()) and not any(len(l) for l in doc.layouts if l.name!='Model'):return None
                return doc
            except Exception:return None
        document=readable()
        for index,command in enumerate(commands):
            if document is not None:break
            destination.unlink(missing_ok=True)
            attempt=dict(command=command)
            try:
                result=subprocess.run(command,capture_output=True,text=True,errors='replace',timeout=45)
                attempt['returncode']=result.returncode
                (destination.parent/f'converter.retry{index+1}.stderr.log').write_text(result.stderr,encoding='utf-8')
                (destination.parent/f'converter.retry{index+1}.stdout.log').write_text(result.stdout,encoding='utf-8')
                document=readable()
            except Exception as exc:attempt['error_type']=type(exc).__name__
            attempts.append(attempt)
        log['attempts']=attempts
        if document is None:
            dump_json(log_path,log);raise original
        document.saveas(destination)
        log.update(status='success',partial_output=True,geometry_complete=False,
            output_file=destination.name,output_sha256=sha256(destination),output_bytes=destination.stat().st_size,
            dxf_version=document.dxfversion,declared_units=int(document.units),modelspace_entity_count=len(document.modelspace()))
        log.setdefault('warnings',[]).append('DWG_PARTIAL_RECOVERY: converter failed; readable source geometry retained after local recovery/retry. Completeness is unverified.')
        dump_json(log_path,log)
        return log
