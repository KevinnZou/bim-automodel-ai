"""Check actual constructed stair connections and protect sourced geometry.

Inferred beam layouts avoid openings during construction. Source beam conflicts
are reported rather than silently changing the original structural geometry.
"""
from .interior import polygon_of


def check_building_connections(components):
    stairs=[c for c in components if c['category']=='stair' and c['geometry_status']=='resolved']
    report=dict(version='building-connections-v1',stairs=[],source_beam_conflicts=[],plate_conflicts=[],verified_engineering_design=False)
    for stair in stairs:
        p=polygon_of(stair);top=stair['z_mm']+stair['height_mm'];parts=stair.get('geometry_parts',[])
        actual_top=max((part['z_mm']+part['height_mm'] for part in parts),default=top)
        peers=[(p.intersection(polygon_of(other)).area/p.union(polygon_of(other)).area,other) for other in stairs if other is not stair and abs(other['z_mm']-top)<1]
        aligned=[other for overlap,other in peers if overlap>=.7]
        surfaces=[c for c in components if c['category'] in ('slab','roof') and not c.get('mesh_vertices_mm') and not c.get('geometry_mesh_parts') and abs(c['z_mm']+c['height_mm']-top)<1 and polygon_of(c).distance(p)<1]
        conflicts=[]
        for c in components:
            if c['geometry_status']!='resolved' or c['category'] not in ('slab','roof','beam'):continue
            if c['category']=='beam':
                if c['z_mm']>=top or c['z_mm']+c['height_mm']<=stair['z_mm']:continue
                if p.intersection(polygon_of(c)).area<=2500:continue
                issue=dict(stair_id=stair['component_id'],beam_id=c['component_id'],inferred=c.get('modeling_basis','').startswith('inferred_'),action='retained_source_geometry_requires_review')
                report['source_beam_conflicts'].append(issue)
                c['warnings']=list(dict.fromkeys([*c.get('warnings',[]),'BEAM_STAIR_CLEARANCE_REQUIRES_REVIEW']))
            else:
                plane=c['z_mm']+c['height_mm']
                if not stair['z_mm']+1<plane<=top+1:continue
                if c.get('mesh_vertices_mm') or c.get('geometry_mesh_parts'):continue # Sloped roof intersection not claimed as validated.
                area=p.intersection(polygon_of(c)).area
                if area>100:
                    issue=dict(stair_id=stair['component_id'],plate_id=c['component_id'],intersection_mm2=area)
                    conflicts.append(issue);report['plate_conflicts'].append(issue)
        row=dict(stair_id=stair['component_id'],total_rise_mm=stair['height_mm'],actual_step_top_mm=actual_top,top_matches_storey=abs(actual_top-top)<1,
            next_stair_ids=[c['component_id'] for c in aligned],stack_status='unique_alignment' if len(aligned)==1 else 'ambiguous_alignment' if len(aligned)>1 else 'no_matching_next_flight',
            arriving_slab_ids=[c['component_id'] for c in surfaces],floor_opening_clear=not conflicts,riser_count=stair.get('extended_metadata',{}).get('riser_count'),
            riser_height_mm=stair.get('extended_metadata',{}).get('riser_height_mm'))
        stair.setdefault('extended_metadata',{})['connection_check']=row
        report['stairs'].append(row)
    report['summary']=dict(stair_count=len(stairs),step_top_mismatch_count=sum(not r['top_matches_storey'] for r in report['stairs']),
        unique_stack_count=sum(r['stack_status']=='unique_alignment' for r in report['stairs']),plate_conflict_count=len(report['plate_conflicts']),source_beam_conflict_count=len(report['source_beam_conflicts']))
    return report
