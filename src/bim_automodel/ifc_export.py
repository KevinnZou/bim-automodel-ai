"""IFC4 rectangle extrusions. Coordinates entering IFC API are SI metres."""
from __future__ import annotations
import math
from pathlib import Path
import numpy as np
import ifcopenshell
import ifcopenshell.api as api
from .common import IFC_CLASSES


def export_ifc(components, path, case_id, topology=None, unit_assumptions=None,modeling_metadata=None,interior=None,furniture=None,tolerant=False,export_errors=None):
    export_errors = export_errors if export_errors is not None else []
    def discard(product, item, stage, exc):
        if not tolerant:raise exc
        if product is not None:api.run('root.remove_product',model,product=product)
        item.pop('ifc_guid',None)
        item['geometry_status']='export_skipped'
        item.setdefault('warnings',[]).append(f'IFC_OBJECT_SKIPPED:{stage}:{type(exc).__name__}')
        export_errors.append(dict(stage=stage,object_id=item.get('component_id',item.get('space_id')),error_type=type(exc).__name__))
    model = api.run('project.create_file', version='IFC4')
    project = api.run('root.create_entity', model, ifc_class='IfcProject', name=case_id)
    if unit_assumptions:
        pset=api.run('pset.add_pset',model,product=project,name='Pset_AutoModelInput')
        api.run('pset.edit_pset',model,pset=pset,properties={
            'UnitAssumptionsJSON':__import__('json').dumps(unit_assumptions,ensure_ascii=False)})
    if modeling_metadata:
        pset=api.run('pset.add_pset',model,product=project,name='Pset_AutoModelDemonstration')
        api.run('pset.edit_pset',model,pset=pset,properties={'ModelingBasis':modeling_metadata.get('profile','architectural_demo'),
            'Verified':False,'SettingsJSON':__import__('json').dumps(modeling_metadata,ensure_ascii=False)})
    # Explicit SI metres: 1000 internal mm -> 1 IFC metre.
    length = api.run('unit.add_si_unit', model, unit_type='LENGTHUNIT')
    area = api.run('unit.add_si_unit', model, unit_type='AREAUNIT')
    volume = api.run('unit.add_si_unit', model, unit_type='VOLUMEUNIT')
    api.run('unit.assign_unit', model, units=[length, area, volume])
    context = api.run('context.add_context', model, context_type='Model')
    body = api.run('context.add_context', model, context_type='Model', context_identifier='Body', target_view='MODEL_VIEW', parent=context)
    site = api.run('root.create_entity', model, ifc_class='IfcSite', name='Site')
    api.run('aggregate.assign_object', model, products=[site], relating_object=project)
    groups=(modeling_metadata or {}).get('buildings') or [dict(region_id='default',label=case_id,model_storey_ids=[])]
    buildings={}
    for group in groups:
        item=api.run('root.create_entity',model,ifc_class='IfcBuilding',name=group['label'])
        api.run('aggregate.assign_object',model,products=[item],relating_object=site)
        buildings[group['region_id']]=item
    group_by_storey={sid:b['region_id'] for b in groups for sid in b['model_storey_ids']}
    storeys = {}
    for sid in sorted({c['storey_id'] for c in [*components,*(furniture or {}).get('items',[])]} or {'UNASSIGNED'}):
        storey = api.run('root.create_entity', model, ifc_class='IfcBuildingStorey', name=sid)
        elevations={c.get('storey_elevation_mm',0.) for c in [*components,*(furniture or {}).get('items',[])] if c['storey_id']==sid}
        if len(elevations)==1:storey.Elevation=next(iter(elevations))/1000
        api.run('aggregate.assign_object', model, products=[storey], relating_object=buildings[group_by_storey.get(sid,groups[0]['region_id'])])
        storeys[sid] = storey
    objects = {}

    def add_shape(product, c):
        if not all(isinstance(c.get(k),(int,float)) and math.isfinite(c[k]) for k in ('x_mm','y_mm','z_mm','rotation_deg','height_mm')) or c['height_mm']<=0:
            raise ValueError('Invalid or non-positive extrusion dimensions')
        if c.get('geometry_parts') or c.get('mesh_vertices_mm') or c.get('geometry_mesh_parts'):
            if c.get('geometry_mesh_parts'):
                vertices=[[[(p[0]-c['x_mm'])/1000,(p[1]-c['y_mm'])/1000,(p[2]-c['z_mm'])/1000] for p in part['vertices_mm']] for part in c['geometry_mesh_parts']]
                representation=api.run('geometry.add_mesh_representation',model,context=body,vertices=vertices,faces=[part['faces'] for part in c['geometry_mesh_parts']])
            elif c.get('mesh_vertices_mm'):
                vertices=[[(p[0]-c['x_mm'])/1000,(p[1]-c['y_mm'])/1000,(p[2]-c['z_mm'])/1000] for p in c['mesh_vertices_mm']]
                representation=api.run('geometry.add_mesh_representation',model,context=body,vertices=[vertices],faces=[c['mesh_faces']])
            else:
                solids=[]
                for part in c['geometry_parts']:
                    if part['height_mm']<=0:raise ValueError('Non-positive part height')
                    ring=[((p[0]-c['x_mm'])/1000,(p[1]-c['y_mm'])/1000) for p in part['footprint_mm']]
                    profile=api.run('profile.add_arbitrary_profile',model,profile=ring+[ring[0]])
                    position=model.create_entity('IfcAxis2Placement3D',Location=model.create_entity('IfcCartesianPoint',Coordinates=(0.,0.,(part['z_mm']-c['z_mm'])/1000)))
                    solids.append(model.create_entity('IfcExtrudedAreaSolid',SweptArea=profile,Position=position,
                        ExtrudedDirection=model.create_entity('IfcDirection',DirectionRatios=(0.,0.,1.)),Depth=part['height_mm']/1000))
                representation=model.create_entity('IfcShapeRepresentation',ContextOfItems=body,RepresentationIdentifier='Body',RepresentationType='SweptSolid',Items=solids)
            api.run('geometry.assign_representation',model,product=product,representation=representation)
            matrix=np.eye(4);matrix[:3,3]=[c['x_mm']/1000,c['y_mm']/1000,c['z_mm']/1000]
            api.run('geometry.edit_object_placement',model,product=product,matrix=matrix,is_si=True)
            return
        if c.get('footprint_kind')=='polygon':
            def local_ring(points):
                ring=[((p[0]-c['x_mm'])/1000,(p[1]-c['y_mm'])/1000) for p in points]
                return ring+[ring[0]]
            outer=local_ring(c['footprint_mm'])
            holes=[local_ring(r) for r in c.get('footprint_holes_mm',[])]
            if holes:
                # The installed with-voids helper creates a 3D outer point list
                # for 2D input. Build explicit IFC4 2D curves for valid profiles.
                def curve(ring):
                    return model.create_entity('IfcIndexedPolyCurve',Points=model.create_entity('IfcCartesianPointList2D',CoordList=ring),SelfIntersect=False)
                profile=model.create_entity('IfcArbitraryProfileDefWithVoids',ProfileType='AREA',OuterCurve=curve(outer),InnerCurves=[curve(r) for r in holes])
            else:profile=api.run('profile.add_arbitrary_profile',model,profile=outer)
            representation=api.run('geometry.add_profile_representation',model,context=body,profile=profile,depth=c['height_mm']/1000,cardinal_point=None)
        else:
            representation = api.run('geometry.add_wall_representation', model, context=body,
                length=c['length_mm'] / 1000, thickness=c['width_mm'] / 1000, height=c['height_mm'] / 1000)
        api.run('geometry.assign_representation', model, product=product, representation=representation)
        angle = math.radians(c['rotation_deg'])
        matrix = np.array([[math.cos(angle), -math.sin(angle), 0, c['x_mm'] / 1000],
                           [math.sin(angle), math.cos(angle), 0, c['y_mm'] / 1000],
                           [0, 0, 1, c['z_mm'] / 1000], [0, 0, 0, 1]], dtype=float)
        api.run('geometry.edit_object_placement', model, product=product, matrix=matrix, is_si=True)

    for c in components:
        if c['geometry_status'] != 'resolved':
            continue
        product=None
        try:
            product = api.run('root.create_entity', model, ifc_class=IFC_CLASSES[c['category']], name=c['label'])
            product.Tag = c['component_id']
            if c['category'] == 'slab':
                product.PredefinedType = 'FLOOR'
            elif c['category']=='roof':product.PredefinedType=c.get('predefined_type','FLAT_ROOF')
            elif c['category']=='stair':product.PredefinedType=c.get('predefined_type','HALF_TURN_STAIR')
            elif c['category']=='railing':product.PredefinedType='GUARDRAIL'
            if c['category'] in ('door', 'window'):
                product.OverallWidth = c['length_mm'] / 1000
                product.OverallHeight = c['height_mm'] / 1000
            add_shape(product, c)
            api.run('spatial.assign_container', model, products=[product], relating_structure=storeys[c['storey_id']])
            pset = api.run('pset.add_pset', model, product=product, name='Pset_AutoModelEvidence')
            api.run('pset.edit_pset', model, pset=pset, properties={
                'ComponentId': c['component_id'], 'Category': c['category'], 'SourceFile': c['source_file'],
                'SourceEntities': ','.join(c['source_entity_ids']), 'GeometryStatus': c['geometry_status'],
                'StoreyId': c['storey_id'], 'EvidenceJSON': __import__('json').dumps(c['dimension_evidence'], ensure_ascii=False),
                'LengthMM': float(c['length_mm']), 'WidthMM': float(c['width_mm']), 'HeightMM': float(c['height_mm'])})
            if c.get('modeling_basis'):
                api.run('pset.edit_pset',model,pset=pset,properties={'ModelingBasis':c['modeling_basis'],
                    'AssumptionsJSON':__import__('json').dumps(c.get('modeling_assumptions',[]),ensure_ascii=False),
                    'SourceEntityPaths':','.join(c.get('source_entity_paths',[]))})
            if c.get('extended_metadata'):
                api.run('pset.edit_pset',model,pset=pset,properties={'Verified':False,
                    'Inferred':c.get('modeling_basis','').startswith(('inferred_','assumed_')),
                    'ExtendedGeometryJSON':__import__('json').dumps(c['extended_metadata'],ensure_ascii=False)})
            objects[c['component_id']] = product
            c['ifc_guid'] = product.GlobalId
        except Exception as exc:
            objects.pop(c['component_id'],None)
            discard(product,c,'component',exc)
    for c in components:
        untyped=c.get('is_untyped_opening') and c['geometry_status']=='unclassified_opening'
        if not untyped and (c['category'] not in ('door', 'window') or c['component_id'] not in objects):
            continue
        host = objects.get(c.get('host_id'))
        if host is None:
            exc=ValueError(f'IFC export requires a host wall for {c["component_id"]}')
            discard(objects.pop(c['component_id'],None),c,'opening_host',exc)
            continue
        opening=None
        try:
            opening = api.run('root.create_entity', model, ifc_class='IfcOpeningElement', name=f'Opening-{c["label"]}')
            opening.PredefinedType = 'OPENING'
            add_shape(opening, {**c,**c.get('opening_geometry',{})})
            api.run('feature.add_feature', model, feature=opening, element=host)
            if untyped:
                opening.Tag=c['component_id'];objects[c['component_id']]=opening;c['ifc_guid']=opening.GlobalId
                pset=api.run('pset.add_pset',model,product=opening,name='Pset_AutoModelEvidence')
                api.run('pset.edit_pset',model,pset=pset,properties={'ComponentId':c['component_id'],'Category':'unclassified_opening',
                    'SourceFile':c['source_file'],'SourceEntities':','.join(c['source_entity_ids']),'StoreyId':c['storey_id'],
                    'GeometryStatus':'unclassified_opening','EvidenceJSON':__import__('json').dumps(c['dimension_evidence'],ensure_ascii=False),
                    'ModelingBasis':c['modeling_basis'],'TypeStatus':'Source opening geometry is known; door/window filling type is unknown.'})
            else:api.run('feature.add_filling', model, opening=opening, element=objects[c['component_id']])
        except Exception as exc:
            if not tolerant:raise
            if opening is not None:api.run('root.remove_product',model,product=opening)
            discard(objects.pop(c['component_id'],None),c,'opening_geometry',exc)
    for edge in topology or []:
        if edge['type']=='opening_in_wall':continue
        a,b=objects.get(edge['component_id']),objects.get(edge['host_id'])
        if a is not None and b is not None:
            model.create_entity('IfcRelConnectsElements',GlobalId=ifcopenshell.guid.new(),
                Name=edge['type'],RelatingElement=a,RelatedElement=b)
    for space in (interior or {}).get('spaces', []):
        product=None
        try:
            product=api.run('root.create_entity',model,ifc_class='IfcSpace',name=space['name'])
            product.LongName=' / '.join(space['source_names']) or space['name']
            product.PredefinedType='INTERNAL'
            api.run('aggregate.assign_object',model,products=[product],relating_object=storeys[space['storey_id']])
            add_shape(product,space)
            space['ifc_guid']=product.GlobalId
            pset=api.run('pset.add_pset',model,product=product,name='Pset_AutoModelSpace')
            api.run('pset.edit_pset',model,pset=pset,properties={
                'SpaceId':space['space_id'],'StoreyId':space['storey_id'],'SourceFile':space['source_file'],
                'NameBasis':space['name_basis'],'SourceLabelsJSON':__import__('json').dumps(space['source_labels'],ensure_ascii=False),
                'BoundaryComponentIdsJSON':__import__('json').dumps(space['boundary_component_ids']),
                'DoorIdsJSON':__import__('json').dumps(space['door_ids']),
                'HeightBasis':space['height_basis'],'HeightVerified':False,'Verified':False,
                'BoundaryHeightEvidenceJSON':__import__('json').dumps(space['boundary_height_evidence'],ensure_ascii=False),
                'WarningsJSON':__import__('json').dumps(space['warnings']),
                'DetectionPolicyJSON':__import__('json').dumps(interior['policy']),
                'FixtureContextJSON':__import__('json').dumps(space.get('name_evidence'),ensure_ascii=False),
                'InternalPartitionIdsJSON':__import__('json').dumps(space.get('internal_partition_component_ids',[])),
                'PartitionCompartmentsJSON':__import__('json').dumps([c for c in interior.get('fixture_context',{}).get('compartments',[]) if c['parent_space_id']==space['space_id']],ensure_ascii=False),
                'NetPlanAreaM2':float(space['area_m2'])})
            qto=api.run('pset.add_qto',model,product=product,name='Qto_SpaceBaseQuantities')
            api.run('pset.edit_qto',model,qto=qto,properties={'NetFloorArea':float(space['area_m2'])})
            # Source-wall adjacency only; connection geometry and thermal boundaries
            # are not inferred. Door IDs retain the passage graph independently.
            for cid in dict.fromkeys([*space['boundary_component_ids'],*space['door_ids']]):
                related=objects.get(cid)
                if related is not None:
                    model.create_entity('IfcRelSpaceBoundary',GlobalId=ifcopenshell.guid.new(),
                        Name='Source-derived adjacency; geometry not supplied',RelatingSpace=product,
                        RelatedBuildingElement=related,PhysicalOrVirtualBoundary='PHYSICAL',InternalOrExternalBoundary='NOTDEFINED')
        except Exception as exc:discard(product,space,'space',exc)
    spaces_by_id={s['space_id']:model.by_guid(s['ifc_guid']) for s in (interior or {}).get('spaces',[]) if s.get('ifc_guid')}
    for item in (furniture or {}).get('items',[]):
        product=None
        try:
            sanitary=item['furniture_kind'] in ('toilet','squat_toilet','urinal','washbasin','sanitary')
            product=api.run('root.create_entity',model,ifc_class='IfcSanitaryTerminal' if sanitary else 'IfcFurniture',name=item['label'])
            product.Tag=item['component_id'];product.ObjectType=item['furniture_kind']
            product.PredefinedType={'chair':'CHAIR','table':'TABLE','cabinet':'USERDEFINED','sofa':'SOFA','bed':'BED','equipment':'USERDEFINED','unknown':'NOTDEFINED',
                'toilet':'TOILETPAN','squat_toilet':'TOILETPAN','urinal':'URINAL','washbasin':'WASHHANDBASIN','sanitary':'NOTDEFINED'}[item['furniture_kind']]
            solids=[]
            for part in item['geometry_parts']:
                ring=[((p[0]-item['x_mm'])/1000,(p[1]-item['y_mm'])/1000) for p in part['footprint_mm']]
                holes=part.get('footprint_holes_mm',[])
                if holes:
                    def curve(points):
                        return model.create_entity('IfcIndexedPolyCurve',Points=model.create_entity('IfcCartesianPointList2D',CoordList=points+[points[0]]),SelfIntersect=False)
                    inner=[[((p[0]-item['x_mm'])/1000,(p[1]-item['y_mm'])/1000) for p in r] for r in holes]
                    profile=model.create_entity('IfcArbitraryProfileDefWithVoids',ProfileType='AREA',OuterCurve=curve(ring),InnerCurves=[curve(r) for r in inner])
                else:profile=api.run('profile.add_arbitrary_profile',model,profile=ring+[ring[0]])
                position=model.create_entity('IfcAxis2Placement3D',Location=model.create_entity('IfcCartesianPoint',Coordinates=(0.,0.,(part['z_mm']-item['z_mm'])/1000)))
                solids.append(model.create_entity('IfcExtrudedAreaSolid',SweptArea=profile,Position=position,
                    ExtrudedDirection=model.create_entity('IfcDirection',DirectionRatios=(0.,0.,1.)),Depth=part['height_mm']/1000))
            representation=model.create_entity('IfcShapeRepresentation',ContextOfItems=body,RepresentationIdentifier='Body',RepresentationType='SweptSolid',Items=solids)
            api.run('geometry.assign_representation',model,product=product,representation=representation)
            matrix=np.eye(4);matrix[:3,3]=[item['x_mm']/1000,item['y_mm']/1000,item['z_mm']/1000]
            api.run('geometry.edit_object_placement',model,product=product,matrix=matrix,is_si=True)
            api.run('spatial.assign_container',model,products=[product],relating_structure=spaces_by_id.get(item['space_id']) or storeys[item['storey_id']])
            pset=api.run('pset.add_pset',model,product=product,name='Pset_AutoModelFurniture')
            api.run('pset.edit_pset',model,pset=pset,properties={
                'ComponentId':item['component_id'],'StoreyId':item['storey_id'],'SourceFile':item['source_file'],
                'SourceEntities':','.join(item['source_entity_ids']),'SourcePathsJSON':__import__('json').dumps(item['source_entity_paths']),
                'FurnitureKind':item['furniture_kind'],'TypeBasis':item['type_basis'],'FootprintBasis':item['footprint_basis'],
                'ShapeDetailBasis':item.get('shape_detail_basis','source_envelope_with_assumed_template'),
                'PlanSymbolEvidenceJSON':__import__('json').dumps(item.get('plan_symbol_evidence'),ensure_ascii=False),
                'SpaceId':item['space_id'] or 'UNASSOCIATED','HeightVerified':False,'HeightMM':item['height_mm'],
                'AssumptionsJSON':__import__('json').dumps(item['modeling_assumptions'],ensure_ascii=False),
                'WarningsJSON':__import__('json').dumps(item['warnings']),'SemanticReviewJSON':__import__('json').dumps(item.get('semantic_review'),ensure_ascii=False),
                'LibraryEvidenceJSON':__import__('json').dumps(item.get('library_evidence'),ensure_ascii=False),
                'LayoutEvidenceJSON':__import__('json').dumps(item.get('layout_evidence') or item.get('compound_evidence'),ensure_ascii=False)})
            if item.get('sanitary_evidence'):
                api.run('pset.edit_pset',model,pset=pset,properties={'SanitaryEvidenceJSON':__import__('json').dumps(item['sanitary_evidence'],ensure_ascii=False)})
            item['ifc_guid']=product.GlobalId
        except Exception as exc:discard(product,item,'furniture',exc)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    model.write(str(path))
    return len(objects)
