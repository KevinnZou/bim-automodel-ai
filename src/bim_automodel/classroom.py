"""Resilient import -> source-derived IFC route for classroom demonstrations.

Strict evaluation stays in pipeline.py. Reference proxies and assumed heights
are explicitly separate from measured building components and accuracy metrics.
"""
from collections import Counter
from copy import deepcopy
import json
import math
from pathlib import Path
import re
import time
import zipfile
from shapely.geometry import LineString,Polygon
from shapely.ops import unary_union
from .common import CATEGORIES,dump_json,write_csv
from .cad import DrawingError


def stage_settings(config,stage,defaults):
    """Allow slower, bounded comparison experiments without changing UI defaults."""
    result=dict(defaults)
    overrides=config.get('llm',{}).get('classroom_stages',{}).get(stage,{})
    limits={'timeout_seconds':(1,180),'budget_seconds':(1,900),'max_attempts':(1,3),
            'max_tool_rounds':(0,6),'max_tool_calls':(0,24),'furniture_groups_per_request':(1,60)}
    for name,(lo,hi) in limits.items():
        if name not in overrides:continue
        value=overrides[name]
        if not isinstance(value,(int,float)) or isinstance(value,bool) or not math.isfinite(value) or not lo<=value<=hi:
            raise ValueError(f'Invalid classroom stage setting: {stage}.{name}')
        if name=='budget_seconds':result['_deadline']=time.monotonic()+value
        else:result[name]=value
    return result


def expand_archives(paths,root):
    expanded=[]
    for index,path in enumerate(paths):
        path=Path(path)
        if path.suffix.lower()!='.zip':expanded.append(path);continue
        folder=Path(root)/f'archive_{index+1}'
        try:
            with zipfile.ZipFile(path) as archive:
                infos=archive.infolist()
                if len(infos)>500 or sum(i.file_size for i in infos)>200*1024*1024:raise DrawingError('Archive exceeds limits')
                for item in infos:
                    if not (folder/item.filename).resolve().is_relative_to(folder.resolve()) or (item.external_attr>>16)&0o170000==0o120000:
                        raise DrawingError('Archive contains an invalid path or symlink')
                manifests=[i for i in infos if Path(i.filename).name in ('case.yaml','case.yml')]
                if len(manifests)==1:expanded.append(path);continue
                archive.extractall(folder)
            drawings=sorted(p for p in folder.rglob('*') if p.suffix.lower() in ('.dxf','.dwg','.pdf') and '__MACOSX' not in p.parts and not p.name.startswith('.'))
            expanded.extend(drawings or [path])
        except Exception:expanded.append(path) # normal import records an honest error
    return expanded


def complete_verticals(components,options):
    from .architectural import DEFAULTS
    from .recognition import update_status
    defaults={**DEFAULTS,**options}
    for c in components:
        cat=c['category']
        if cat not in CATEGORIES:continue
        if c.get('geometry_status') in ('resolved','unclassified_opening'):continue
        for field,value in [('height_mm',defaults[f'{cat}_height_mm']),('z_mm',defaults['window_sill_mm'] if cat=='window' else 0.)]:
            if c.get(field) is None:
                c[field]=float(value);c.setdefault('modeling_assumptions',[]).append(dict(parameter=field,value=float(value),unit='mm',verified=False))
                c['dimension_evidence'].append(dict(field=field,value=c[field],source_type='DEMO_PARAMETER',source_file=c['source_file'],entity_ids=[],calculation='Classroom vertical default; not measured from CAD.'))
                c['modeling_basis']='classroom_vertical_default';c['warnings'].append('DEMO_VERTICAL_DIMENSIONS')
        # Known wall layers with actual paired source lines are allowed without
        # a dimension schedule, with source-derived thickness and explicit height.
        if cat=='wall' and c.get('layer') and c.get('geometry_derivation'):
            c['warnings']=[w for w in c['warnings'] if w!='PARALLEL_PAIR_WALL_SOURCE_REQUIRED']
        update_status(c)
    return components


def reference_components(drawing,case_id):
    """Actual source lines/ink become neutral proxies, never invented walls."""
    grouped={};sources={};result=[]
    entities=drawing['entities']
    points=[p for e in entities for p in e.get('curve_points_mm',e.get('points_mm',[])) if len(p)>=2 and all(math.isfinite(v) for v in p[:2])]
    if not points:return []
    span=max(max(p[i] for p in points)-min(p[i] for p in points) for i in (0,1))
    stroke=max(.5,min(100.,span/2000));height=max(1.,min(1000.,span/30))
    for e in entities:
        if e.get('status')=='parse_error' or e['type'] not in ('LINE','LWPOLYLINE','POLYLINE','ARC','CIRCLE','ELLIPSE','SPLINE'):continue
        if re.search(r'DIM|TEXT|ANNO|图框|标注|文字|TTLB',e.get('layer',''),re.I):continue
        pts=e.get('curve_points_mm') or e.get('points_mm',[])
        if len(pts)<2 or not all(math.isfinite(v) for p in pts for v in p[:2]):continue
        xy=[p[:2] for p in pts]
        sid=e.get('storey_id','轮廓参考')
        key=(e.get('source_file',drawing['source_file']),sid)
        try:
            if e.get('raster_ink'):poly=Polygon(xy,e.get('footprint_holes_mm',[]))
            else:
                if e.get('closed') and xy[0]!=xy[-1]:xy.append(xy[0])
                poly=LineString(xy).buffer(stroke/2,cap_style='flat',join_style='mitre')
            if poly.is_empty or not poly.is_valid or poly.area<=0:continue
            grouped.setdefault(key,[]).append(poly);sources.setdefault(key,[]).append(e)
        except Exception:continue
    for key,polys in grouped.items():
        merged=unary_union(polys)
        polygons=[merged] if merged.geom_type=='Polygon' else list(getattr(merged,'geoms',[]))
        for polygon in polygons:
            if polygon.geom_type!='Polygon' or polygon.area<=0:continue
            ids=[e['entity_id'] for p,e in zip(polys,sources[key]) if p.intersects(polygon)]
            n=len(result)+1;xmin,ymin,xmax,ymax=polygon.bounds
            result.append(dict(component_id=f'{case_id}:reference{n}',candidate_uid=f'reference{n}',case_id=case_id,
                storey_id=key[1],label=f'轮廓参考 {n:03}',category='reference',source_file=key[0],source_entity_ids=list(dict.fromkeys(ids)),
                geometry_status='resolved',semantic_confidence=None,confidence_basis='unclassified_source_geometry',host_id=None,
                footprint_kind='polygon',footprint_mm=[list(p) for p in polygon.exterior.coords[:-1]],
                footprint_holes_mm=[[list(p) for p in ring.coords[:-1]] for ring in polygon.interiors],
                x_mm=xmin,y_mm=ymin,z_mm=0.,length_mm=xmax-xmin,width_mm=ymax-ymin,height_mm=height,rotation_deg=0.,
                modeling_basis='source_ink_reference_not_architectural_bim',modeling_assumptions=[dict(parameter='reference_extrusion_height_mm',value=height,verified=False),dict(parameter='line_stroke_mm',value=stroke,verified=False)],
                warnings=['REFERENCE_ONLY_NO_ARCHITECTURAL_CLASS','DEMO_VERTICAL_DIMENSIONS'],dimension_evidence=[dict(field='footprint_mm',value=None,source_type='DERIVED',source_file=key[0],entity_ids=ids,calculation='Source line buffer / raster ink trace; no building type inferred.')]))
    return result


def process_case(source,out,case_id,config,options,mode,allow_cloud,unit_override,ids_path):
    from .ingestion import import_case
    from .architectural import build_architectural_demo,has_dimension_schedule
    from .recognition import recognize,bind_topology
    from .ifc_export import export_ifc
    from .validation import validate_ifc,mesh_figure
    from .preview import render_plan
    from .interior import detect_interiors,plan_figure
    from .furniture import detect_furniture,review_furniture
    from .understanding import understand
    from .architectural_ai import review_architecture
    from .llm import enrich
    events=[];export_errors=[]
    def attempt(stage,fn,fallback):
        try:return fn()
        except Exception as exc:
            events.append(dict(stage=stage,error_type=type(exc).__name__,action='retained_available_source_model'))
            return fallback() if callable(fallback) else fallback
    drawing=import_case(source,out/'input',unit_override,classroom=True)
    llm=dict(status='not_requested',calls=[],stages={})
    cloud=allow_cloud and mode=='fusion' and not drawing.get('pdf_reference')
    if allow_cloud and mode=='fusion':
        from .drawing_intake import analyze_drawing
        intake_settings={**config.get('llm',{}),'max_attempts':2,'timeout_seconds':35,
                         'max_tool_rounds':2,'max_tool_calls':6,'thinking_enabled':True,
                         '_deadline':time.monotonic()+75}
        if config.get('llm',{}).get('deep_recognition'):
            intake_settings.update(timeout_seconds=60,max_attempts=3,max_tool_rounds=4,max_tool_calls=12,_deadline=time.monotonic()+180)
        intake_settings=stage_settings(config,'intake',intake_settings)
        intake=attempt('drawing_intake',lambda:analyze_drawing(drawing,out,allow_cloud=True,settings=intake_settings),None)
        if intake:
            llm.update(status=intake['status'],model=intake.get('model'))
            llm['calls'].extend(intake.get('calls',[]));llm['stages']['drawing_intake']=intake['status']
        else:llm['stages']['drawing_intake']='failed_or_partial'
    dump_json(out/'entities.json',drawing)
    def preview(components):
        def placeholder():
            from PIL import Image
            Image.new('RGB',(1000,700),'white').save(out/'plan.png')
        attempt('plan_preview',lambda:render_plan(drawing,components,out/'plan.png'),placeholder)
    demo=None
    if options.get('enabled',True) and not has_dimension_schedule(drawing) and not drawing.get('pdf_reference') and not drawing.get('independent_plans'):
        demo=attempt('source_architecture',lambda:build_architectural_demo(drawing,case_id,{'split_independent_plans':True,**options}),None)
    if demo:components,modeling=demo;drawing['architectural_demo']=modeling
    else:components=attempt('local_recognition',lambda:recognize(drawing,case_id,mode='expanded_rules',settings=config.get('recognition')),[]);modeling=None
    complete_verticals(components,options)
    from .vertical_annotations import apply_vertical_annotations
    annotation_metadata=modeling if modeling is not None else {}
    annotations=attempt('vertical_annotations',lambda:apply_vertical_annotations(components,drawing,annotation_metadata),dict(applied=[],conflicts=[],accepted=[]))
    from .level_context import reconcile_full_height_members
    annotations['full_height_reconciliation']=attempt('full_height_reconciliation',lambda:reconcile_full_height_members(components,annotation_metadata),[])
    from .architectural import complete_mixed_outlines
    additional=attempt('mixed_source_outlines',lambda:complete_mixed_outlines(components,drawing,annotation_metadata,case_id),[])
    components.extend(additional)
    annotations['additional_source_outline_count']=len(additional)
    from .opening_schedule import apply_opening_schedules
    opening_dimensions=attempt('opening_schedules',lambda:apply_opening_schedules(components,drawing,annotation_metadata),dict(rows=[],applied=[],conflicts=[]))
    dump_json(out/'opening_dimensions.json',opening_dimensions)
    dump_json(out/'vertical_annotations.json',annotations)
    topology=attempt('topology',lambda:bind_topology(components),[])
    # After bounded intake, write the core IFC before optional review/details.
    export_ifc(components,out/'model.ifc',case_id,topology=topology,unit_assumptions=drawing.get('unit_assumptions'),modeling_metadata=modeling,tolerant=True,export_errors=export_errors)
    preview(components)
    settings={**config.get('llm',{}),'max_attempts':1,'timeout_seconds':15,'max_tool_rounds':1,'max_tool_calls':3,'repair_associations':False,'_deadline':time.monotonic()+35}
    if config.get('llm',{}).get('deep_recognition'):
        settings.update(timeout_seconds=60,max_attempts=3,max_tool_rounds=3,max_tool_calls=9,_deadline=time.monotonic()+180)
    settings=stage_settings(config,'review',settings)
    if cloud:
        before=deepcopy(components)
        if demo:
            log=attempt('architectural_ai',lambda:review_architecture(components,drawing,out,allow_cloud=True,settings=settings),None)
            if log is None:components=before
        else:
            log=attempt('drawing_understanding',lambda:understand(drawing,out,allow_cloud=True,settings=settings),None)
            if log and log.get('status')=='success':
                components=attempt('semantic_recognition',lambda:recognize(drawing,case_id,mode='fusion',settings=config.get('recognition')),before)
                complete_verticals(components,options)
                annotation_metadata={}
                annotations=attempt('reviewed_vertical_annotations',lambda:apply_vertical_annotations(components,drawing,annotation_metadata),annotations)
                dump_json(out/'vertical_annotations.json',annotations)
            semantic=attempt('semantic_review',lambda:enrich(components,drawing,out/'plan.png',out/'llm_log.json',allow_cloud=True,settings=settings),None)
            if semantic:llm['calls'].extend(semantic.get('calls',[]));llm['stages']['semantic_classification']=semantic['status']
        if log:llm.update(status=log['status'],model=log.get('model'));llm['calls'].extend(log.get('calls',[]));llm['stages']['drawing_understanding']=log['status']
        else:llm['status']='failed_or_partial'
        complete_verticals(components,options)
        opening_dimensions=attempt('reviewed_opening_schedules',lambda:apply_opening_schedules(components,drawing,annotation_metadata),opening_dimensions)
        dump_json(out/'opening_dimensions.json',opening_dimensions)
        topology=attempt('reviewed_topology',lambda:bind_topology(components),topology)
    empty_interior=dict(spaces=[],door_connections=[],storeys=[],excluded_regions=[],unassociated_labels=[],policy={},summary=dict(space_count=0,named_space_count=0))
    interior=attempt('interiors',lambda:detect_interiors(components,drawing,modeling),empty_interior)
    from .extended_building import detect_extended_components,cut_slab_stair_voids
    extended=attempt('extended_building',lambda:detect_extended_components(components,drawing,interior,annotation_metadata,case_id,options),dict(components=[],summary={},rejected=[]))
    components.extend(extended['components'])
    extended_ids={h for c in extended['components'] for h in c['source_entity_ids']}
    def supersedes(old,new):
        if old['storey_id']!=new['storey_id'] or not set(old['source_entity_ids'])<=set(new['source_entity_ids']):return False
        if old['category']=='unknown':return True
        return (new['category'] in ('roof','stair','railing','curtain_wall') and old['category']!=new['category']
            and new.get('modeling_basis','').startswith('source_') and old['layer']==new['layer']
            and set(old['source_entity_ids'])==set(new['source_entity_ids']))
    superseded=[c for c in components if c not in extended['components'] and not c.get('is_untyped_opening')
        and set(c['source_entity_ids'])<=extended_ids and any(supersedes(c,x) for x in extended['components'])]
    extended['superseded_components']=superseded
    components[:]=[c for c in components if c not in superseded]
    components,floor_voids=attempt('slab_stair_voids',lambda:cut_slab_stair_voids(components),(components,[]))
    extended['floor_void_adjustments']=floor_voids
    from .building_connections import check_building_connections
    connections=attempt('building_connections',lambda:check_building_connections(components),dict(summary={}))
    dump_json(out/'building_connections.json',connections)
    if modeling and extended['components']:
        modeling['source_model_note']=modeling['note']
        modeling['note']='Source architectural components retained; source roof/stair/railing additions and explicitly inferred floor/beam completion are separately archived in building_completion.json. Inferred structure and vertical parameters are unverified.'
        modeling['component_counts']=dict(Counter(c['category'] for c in components))
    topology=attempt('completed_topology',lambda:bind_topology(components),topology)
    dump_json(out/'building_completion.json',extended)
    empty_furniture=dict(items=[],rejected=[],unsupported=[],policy={},summary=dict(count=0,types={},unclassified_count=0),symbol_library=dict(version='unavailable',decisions=[]))
    furniture=attempt('furniture',lambda:detect_furniture(drawing,components,interior,modeling),empty_furniture)
    from .interior_context import complete_interior_context
    attempt('interior_fixture_context',lambda:complete_interior_context(interior,furniture,components),None)
    furniture_settings={**settings,'_deadline':time.monotonic()+25,'furniture_unknown_only':True,
                        'furniture_text_only':True,'furniture_require_detail':True,'furniture_groups_per_request':8,'timeout_seconds':12}
    if config.get('llm',{}).get('deep_recognition'):
        furniture_settings.update(timeout_seconds=60,max_attempts=2,furniture_text_only=False,furniture_unknown_only=False,
                                  furniture_groups_per_request=12,_deadline=time.monotonic()+300,_drawing=drawing)
    furniture_settings=stage_settings(config,'furniture',furniture_settings)
    log=attempt('furniture_review',lambda:review_furniture(furniture,out,allow_cloud=cloud,settings=furniture_settings),dict(calls=[],status='failed'))
    attempt('reviewed_interior_fixture_context',lambda:complete_interior_context(interior,furniture,components),None)
    llm['calls'].extend(log.get('calls',[]));llm['stages']['furniture_semantics']=log['status']
    llm['effective_actions']=dict(plan_decisions=drawing.get('ai_plan_decisions',[]),
        plan_grouping_applied=bool(annotation_metadata.get('ai_grouping_applied')),
        source_objects_proposed=len(drawing.get('intake_objects',[])),
        source_objects_adopted=sum(bool(c.get('ai_source_object')) for c in furniture['items']),
        building_category_changes=json.loads((out/'understanding_log.json').read_text(encoding='utf-8')).get('adopted_category_changes',[]) if (out/'understanding_log.json').exists() else [],
        furniture_type_changes=log.get('adopted_type_changes',[]))
    dump_json(out/'model_actions.json',llm['effective_actions'])
    if any(value in ('failed','failed_or_partial') for value in llm['stages'].values()):llm['status']='failed_or_partial'
    from .furniture import reconcile_building_candidates
    components,furniture_candidates=attempt('furniture_candidate_reconciliation',lambda:reconcile_building_candidates(components,furniture),(components,[]))
    from .drawing_intake import attach_intake_evidence
    attach_intake_evidence([*components,*furniture['items']],drawing)
    extended['superseded_furniture_candidates']=furniture_candidates
    dump_json(out/'building_completion.json',extended)
    topology=attempt('furniture_topology',lambda:bind_topology(components),topology)
    for c in components:c.pop('ifc_guid',None)
    count=export_ifc(components,out/'model.ifc',case_id,topology=topology,unit_assumptions=drawing.get('unit_assumptions'),modeling_metadata=modeling,interior=interior,furniture=furniture,tolerant=True,export_errors=export_errors)
    validation=validate_ifc(out/'model.ifc',out,ids_path)
    # Reject only objects whose actual OpenCascade shape failed. Re-export the
    # remaining source model once, including removal of orphaned openings.
    bad={e['guid'] for e in validation.get('geometry_errors',[]) if e.get('guid')}
    bad.update(e['guid'] for e in validation.get('spaces',[]) if not e['valid'])
    if bad:
        for c in [*components,*interior['spaces'],*furniture['items']]:
            if c.get('ifc_guid') in bad:
                export_errors.append(dict(stage='geometry_validation',object_id=c.get('component_id',c.get('space_id')),error_type='InvalidIFCGeometry'))
                c['geometry_status']='export_skipped';c.pop('ifc_guid',None)
        interior['spaces']=[s for s in interior['spaces'] if s.get('geometry_status')!='export_skipped']
        furniture['items']=[s for s in furniture['items'] if s.get('geometry_status')!='export_skipped']
        count=export_ifc(components,out/'model.ifc',case_id,topology=topology,unit_assumptions=drawing.get('unit_assumptions'),modeling_metadata=modeling,interior=interior,furniture=furniture,tolerant=True,export_errors=export_errors)
        validation=validate_ifc(out/'model.ifc',out,ids_path)
    reference=False
    if not validation['total_mesh_count']:
        proxies=reference_components(drawing,case_id)
        if not proxies:raise DrawingError('No usable source geometry remained; original input and parsed entities retained.',code='NO_USABLE_GEOMETRY')
        components.extend(proxies);reference=True
        count=export_ifc(components,out/'model.ifc',case_id,unit_assumptions=drawing.get('unit_assumptions'),modeling_metadata=modeling,interior=interior,furniture=furniture,tolerant=True,export_errors=export_errors)
        validation=validate_ifc(out/'model.ifc',out,ids_path)
        events.append(dict(stage='source_reference',action='source_linework_or_ink_extruded_as_neutral_proxy',architectural_bim=False))
    preview(components)
    from .plan_exports import export_plan_models
    split_plans=attempt('independent_plan_exports',lambda:export_plan_models(components,interior,furniture,modeling,drawing,out,case_id,ids_path),[])
    if modeling:
        modeling['component_counts']=dict(Counter(c['category'] for c in components));dump_json(out/'architectural_demo.json',modeling)
    furniture['summary']['exported_count']=sum(bool(c.get('ifc_guid')) for c in furniture['items'])
    interior['summary']['exported_count']=sum(bool(c.get('ifc_guid')) for c in interior['spaces'])
    dump_json(out/'entities.json',drawing);write_csv(out/'entities.csv',drawing['entities'])
    write_csv(out/'layers.csv',[dict(layer=k,entity_count=v) for k,v in Counter(e['layer'] for e in drawing['entities']).items()])
    for name,data in [('predictions',components),('topology',topology),('interior',interior),('furniture',furniture),('llm_log',llm),('fallback_log',dict(events=events,export_errors=export_errors))]:dump_json(out/f'{name}.json',data)
    for name,rows in [('predictions',components),('spaces',interior['spaces']),('door_spaces',interior['door_connections']),('furniture',furniture['items'])]:write_csv(out/f'{name}.csv',rows)
    meshes=json.loads((out/'meshes.json').read_text(encoding='utf-8'))
    from .source_comparison import compare_source_ifc
    comparison=attempt('source_ifc_comparison',lambda:compare_source_ifc(drawing,components,furniture,meshes,annotation_metadata,out),dict(floors=[]))
    attempt('html_viewer',lambda:mesh_figure(meshes).write_html(str(out/'viewer.html'),include_plotlyjs=True,config={'scrollZoom':True,'displaylogo':False}),None)
    dump_json(out/'fallback_log.json',dict(events=events,export_errors=export_errors))
    inferred=lambda c:c.get('modeling_basis','').startswith(('inferred_','assumed_'))
    numeric=[(c,k) for c in components if c.get('ifc_guid') and c['category'] in CATEGORIES and not inferred(c) for k in ('x_mm','y_mm','z_mm','length_mm','width_mm','height_mm','rotation_deg')]
    evidenced=sum(any(e['field']==k and e['value']==c[k] and e['entity_ids'] for e in c['dimension_evidence']) for c,k in numeric)
    from .import_quality import assess_recognition_quality
    recognition_quality=assess_recognition_quality(drawing,components)
    dump_json(out/'recognition_quality.json',recognition_quality)
    return dict(status=('partial' if recognition_quality['missing_source_classes'] else 'completed') if validation['passed'] else 'validation_failed',
        recognition_quality=recognition_quality,dataset_kind=drawing['dataset_kind'],
        entity_count=len(drawing['entities']),predicted_count=len(components),ifc_count=count,unresolved_count=sum(c['geometry_status']!='resolved' for c in components),
        categories=dict(Counter(c['category'] for c in components)),topology_edges=len(topology),unit_assumptions=drawing.get('unit_assumptions',[]),
        interior_summary=interior['summary'],furniture_summary=furniture['summary'],llm_status=llm['status'],
        intake_status=llm['stages'].get('drawing_intake','not_requested'),understanding_status=llm['stages'].get('drawing_understanding','not_requested'),
        building_completion_summary=extended['summary'],split_plans=split_plans,
        annotation_summary=dict(accepted_count=len(annotations['accepted']),applied_field_count=len(annotations['applied']),conflict_count=len(annotations['conflicts']),
            contextual_floor_count=len(annotations.get('contextual_elevations',{}).get('accepted',[])),full_height_reconciliation_count=len(annotations.get('full_height_reconciliation',[])),
            changed_floor_count=len(annotations.get('level_changes',[])),source_symbols_requiring_review=sum(r.get('reason')=='NATIVE_ELEVATION_UNIT_AND_LOCAL_SCOPE_REQUIRE_REVIEW' for r in annotations.get('rejected',[]))),
        building_connection_summary=connections['summary'],
        source_comparison_summary=dict(floor_count=len(comparison['floors']),report='source-ifc-comparison.json'),
        inferred_component_count=sum(inferred(c) and bool(c.get('ifc_guid')) for c in components),
        validation_passed=validation['passed'],ids_pass_rate=validation['ids_component_pass_rate'],geometry_numeric_evidence_ratio=evidenced/len(numeric) if numeric else None,
        warnings=drawing['warnings'],excluded_candidate_count=len(drawing.get('excluded_candidates',[])),fallback_events=events,export_errors=export_errors,
        reference_only=reference,modeling_profile=modeling['profile'] if modeling else ('source_reference' if reference else 'classroom'),architectural_demo=modeling,
        limitation='Source-derived classroom model. Missing vertical dimensions are explicit assumptions; neutral reference proxies do not certify architectural recognition.')
