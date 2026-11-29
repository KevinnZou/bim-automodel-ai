from __future__ import annotations
import json
from pathlib import Path
import numpy as np
import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.shape
import ifcopenshell.validate
from ifctester import ids, reporter
from .common import CATEGORIES, MEASURABLE_CATEGORIES, COLORS, IFC_CLASSES, dump_json


def create_ids(path):
    spec = ids.Ids(title='AutoModel course minimum information requirements', version='0.1')
    for category in MEASURABLE_CATEGORIES:
        requirement = ids.Specification(name=f'{category}: source traceability', minOccurs=0, ifcVersion=['IFC4'])
        requirement.applicability.append(ids.Entity(name=IFC_CLASSES[category].upper()))
        requirement.requirements.append(ids.Attribute(name='Name'))
        for name in ('ComponentId', 'Category', 'SourceFile', 'SourceEntities', 'GeometryStatus', 'StoreyId', 'EvidenceJSON'):
            requirement.requirements.append(ids.Property(propertySet='Pset_AutoModelEvidence', baseName=name, dataType='IFCLABEL' if name != 'EvidenceJSON' else 'IFCLABEL'))
        spec.specifications.append(requirement)
    spec.to_xml(str(path))
    return spec


def validate_ifc(path, out, ids_path):
    model = ifcopenshell.open(str(path))
    logger = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(model, logger, express_rules=True)
    issues = [{k: str(v) for k, v in item.items()} for item in logger.statements]
    spec = ids.open(str(ids_path), validate=True)
    spec.validate(model)
    rep = reporter.Json(spec)
    results = rep.report()
    rep.to_file(str(out / 'ids_report.json'))
    html = reporter.Html(spec)
    html.report()
    html.to_file(str(out / 'ids_report.html'))
    meshes, geometry_errors, relations = [], [], []
    settings = ifcopenshell.geom.settings()
    settings.set(settings.USE_WORLD_COORDS, True)
    guid_category = {cls: cat for cat, cls in IFC_CLASSES.items()}
    guid_category['IfcFurniture']='furniture'
    guid_category['IfcSanitaryTerminal']='furniture'
    for product in model.by_type('IfcElement'):
        if product.is_a() not in guid_category:
            continue
        try:
            shape = ifcopenshell.geom.create_shape(settings, product)
            vertices = np.array(shape.geometry.verts).reshape(-1, 3)
            faces = np.array(shape.geometry.faces).reshape(-1, 3)
            meshes.append(dict(guid=product.GlobalId, component_id=product.Tag, label=product.Name,
                category=guid_category[product.is_a()], vertices_m=vertices.tolist(), faces=faces.tolist(),
                bounds_m=[vertices.min(axis=0).tolist(), vertices.max(axis=0).tolist()],
                volume_m3=float(ifcopenshell.util.shape.get_volume(shape.geometry))))
        except Exception as exc:
            geometry_errors.append(dict(guid=product.GlobalId, error=type(exc).__name__))
    for category in ('door', 'window'):
        for product in model.by_type(IFC_CLASSES[category]):
            fillings = list(product.FillsVoids)
            valid = len(fillings) == 1 and len(fillings[0].RelatingOpeningElement.VoidsElements) == 1
            relations.append(dict(guid=product.GlobalId, opening_and_wall_valid=valid))
    unfilled=[]
    for opening in model.by_type('IfcOpeningElement'):
        if not opening.HasFillings:
            valid=len(opening.VoidsElements)==1
            unfilled.append(dict(guid=opening.GlobalId,host_valid=valid,
                note='Source opening retained without inventing a door/window filling type.'))
    spaces=[]
    for space in model.by_type('IfcSpace'):
        try:
            shape=ifcopenshell.geom.create_shape(settings,space)
            volume=float(ifcopenshell.util.shape.get_volume(shape.geometry))
            valid=volume>0 and len(space.Decomposes)==1 and space.Decomposes[0].RelatingObject.is_a('IfcBuildingStorey')
            spaces.append(dict(guid=space.GlobalId,name=space.Name,volume_m3=volume,valid=valid))
        except Exception as exc:
            spaces.append(dict(guid=space.GlobalId,name=space.Name,valid=False,error=type(exc).__name__))
    applicable = sum(len(s.applicable_entities) for s in spec.specifications)
    passed = sum(len(s.passed_entities) for s in spec.specifications)
    ids_passed = all(s.status is not False for s in spec.specifications)
    summary = dict(schema_issue_count=len(issues), schema_issues=issues, geometry_error_count=len(geometry_errors),
        geometry_errors=geometry_errors, mesh_count=sum(m['category'] in CATEGORIES for m in meshes),
        reference_mesh_count=sum(m['category']=='reference' for m in meshes),
        extended_mesh_count=sum(m['category'] in ('roof','stair','railing','curtain_wall') for m in meshes),
        furniture_mesh_count=sum(m['category']=='furniture' for m in meshes),total_mesh_count=len(meshes),ids_status='passed' if ids_passed else 'failed',
        ids_applicable_components=applicable, ids_passed_components=passed,
        ids_component_pass_rate=passed / applicable if applicable else None,
        ids_note='Information requirements only; does not certify recognition or engineering correctness.',
        opening_relations=relations,
        unclassified_openings=unfilled,
        spaces=spaces,space_count=len(spaces),space_geometry_error_count=sum(not s['valid'] for s in spaces),
        passed=not issues and not geometry_errors and all(r['opening_and_wall_valid'] for r in relations)
            and all(r['host_valid'] for r in unfilled) and all(s['valid'] for s in spaces) and ids_passed and len(meshes) > 0)
    dump_json(out / 'meshes.json', meshes)
    dump_json(out / 'validation.json', summary)
    return summary


def fitted_mesh_aspect(meshes):
    """Uniform scale inside a radius .75 sphere, including flat/long cut views.

    Fits both our perspective camera and Plotly's built-in reset camera. Scaling
    by the geometric mean (aspectmode=data) can magnify a very flat floor.
    """
    points=np.array([v for m in meshes for v in m['vertices_m']])
    spans=np.ptp(points,axis=0) if points.size else np.ones(3)
    diagonal=max(float(np.linalg.norm(spans)),.001)
    return dict(zip(('x','y','z'),[max(1.5*float(v)/diagonal,.001) for v in spans]))


def mesh_figure(meshes, selected=None):
    import plotly.graph_objects as go
    fig = go.Figure()
    # One trace per class keeps large real drawings responsive. Per-vertex
    # hover data still identifies the actual IFC element.
    from collections import defaultdict
    groups=defaultdict(list)
    for m in meshes:
        if selected is None or m['category'] in selected:groups[m['category']].append(m)
    for category,items in groups.items():
        vertices=[];faces=[];hover=[]
        for m in items:
            offset=len(vertices);vertices.extend(m['vertices_m'])
            faces.extend([[index+offset for index in f] for f in m['faces']])
            hover.extend([[m['label'],m['guid']] for _ in m['vertices_m']])
        v,f=np.array(vertices),np.array(faces)
        fig.add_trace(go.Mesh3d(x=v[:, 0], y=v[:, 1], z=v[:, 2], i=f[:, 0], j=f[:, 1], k=f[:, 2],
            name=category, legendgroup=category, color=COLORS.get(category,'#bd965f'), opacity=.25 if category in ('slab','roof') else .88,
            customdata=hover,hovertemplate='%{customdata[0]}<br>%{customdata[1]}<extra></extra>',showlegend=True))
    fig.update_layout(height=600, margin=dict(l=0, r=0, t=0, b=0), paper_bgcolor='white',
        scene=dict(dragmode='orbit',aspectmode='manual',aspectratio=fitted_mesh_aspect(meshes), xaxis_title='X (m)', yaxis_title='Y (m)', zaxis_title='Z (m)',
                   camera=dict(eye=dict(x=1.,y=-1.35,z=1.55),projection=dict(type='perspective'))),
        # Orbit already combines left-drag rotation, right/Ctrl-drag panning,
        # middle/Alt-drag zoom and the wheel. Mode switching is unnecessary and
        # may reapply a stale layout camera after a drag in embedded Plotly.
        modebar=dict(remove=['zoom3d','pan3d','orbitRotation','tableRotation','resetCameraLastSave3d']),
        legend=dict(orientation='h',y=0), uirevision='ifc-model-v2')
    return fig
