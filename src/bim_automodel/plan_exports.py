"""Independent, source-scoped IFC files for multiple plans in one CAD file."""
from copy import deepcopy
from .common import dump_json


def plan_preview_bounds(drawing,bounds):
    """Fit source ink in the selected cell, omitting whitespace between plans."""
    left,bottom,right,top=bounds
    points=[]
    for e in drawing['entities']:
        pts=e.get('curve_points_mm') or e.get('points_mm',[])
        if pts and all(left<=p[0]<=right and bottom<=p[1]<=top for p in pts):points.extend(pts)
    if not points:return bounds
    xmin,ymin=min(p[0] for p in points),min(p[1] for p in points)
    xmax,ymax=max(p[0] for p in points),max(p[1] for p in points)
    pad=max(xmax-xmin,ymax-ymin,500)*.04
    return [max(left,xmin-pad),max(bottom,ymin-pad),min(right,xmax+pad),min(top,ymax+pad)]


def export_plan_models(components, interior, furniture, metadata, drawing, out, case_id, ids_path):
    if not metadata or not metadata.get('all_independent_plans'):return []
    from .ifc_export import export_ifc
    from .recognition import bind_topology
    from .validation import validate_ifc
    from .preview import render_plan
    regions={r['region_id']:r for r in metadata['available_regions']}
    records=[]
    grouped=metadata.get('independent_buildings',False)
    units=metadata['buildings'] if grouped else [dict(region_id=l['region_id'],label=l['label'],model_storey_ids=[l['label']],bounds=regions[l['region_id']]['bounds']) for l in metadata['storeys']]
    for index,unit in enumerate(units,1):
        sids=unit['model_storey_ids'];region=unit if grouped else regions[unit['region_id']]
        levels=[l for l in metadata['storeys'] if l['label'] in sids]
        folder=out/'plans'/f'plan_{index:02d}';folder.mkdir(parents=True,exist_ok=True)
        parts=deepcopy([c for c in components if c['storey_id'] in sids])
        rooms=deepcopy({**interior,'spaces':[s for s in interior['spaces'] if s['storey_id'] in sids]})
        objects=deepcopy({**furniture,'items':[f for f in furniture['items'] if f['storey_id'] in sids]})
        meta=deepcopy({**metadata,'selected_region':region,'storeys':levels,'all_independent_plans':False})
        if grouped:meta['buildings']=[unit]
        record=dict(region_id=region['region_id'],label=unit['label'],storey_id=sids[0] if len(sids)==1 else None,storey_ids=sids,bounds_mm=region['bounds'],
                    ifc_file=str((folder/'model.ifc').relative_to(out)),preview_file=str((folder/'source.png').relative_to(out)),
                    component_count=0,furniture_count=len(objects['items']),space_count=len(rooms['spaces']),
                    validation_passed=False,export_errors=[])
        # An optional per-plan artifact must not discard the successful plans
        # or the already validated combined model when one export fails.
        try:
            record['component_count']=export_ifc(parts,folder/'model.ifc',f'{case_id}_plan_{index:02d}',topology=bind_topology(parts),
                             unit_assumptions=drawing.get('unit_assumptions'),modeling_metadata=meta,
                             interior=rooms,furniture=objects,tolerant=True,export_errors=record['export_errors'])
            record['validation_passed']=validate_ifc(folder/'model.ifc',folder,ids_path)['passed']
        except Exception as exc:
            record['export_errors'].append(dict(stage='plan_export',error_type=type(exc).__name__))
        try:
            render_plan(drawing,[],folder/'source.png',bounds_mm=plan_preview_bounds(drawing,region['bounds']),show_source_text=True)
        except Exception as exc:
            record['export_errors'].append(dict(stage='plan_preview',error_type=type(exc).__name__))
        dump_json(folder/'plan.json',record);records.append(record)
    dump_json(out/'split_plans.json',records)
    return records
