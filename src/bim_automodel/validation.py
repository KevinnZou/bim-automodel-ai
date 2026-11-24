from __future__ import annotations
import json
from pathlib import Path
import numpy as np
import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.shape
import ifcopenshell.validate
from ifctester import ids, reporter
from .common import CATEGORIES, COLORS, IFC_CLASSES, dump_json


def create_ids(path):
    spec = ids.Ids(title='AutoModel course minimum information requirements', version='0.1')
    for category in CATEGORIES:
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
    applicable = sum(len(s.applicable_entities) for s in spec.specifications)
    passed = sum(len(s.passed_entities) for s in spec.specifications)
    ids_passed = all(s.status is not False for s in spec.specifications)
    summary = dict(schema_issue_count=len(issues), schema_issues=issues, geometry_error_count=len(geometry_errors),
        geometry_errors=geometry_errors, mesh_count=len(meshes), ids_status='passed' if ids_passed else 'failed',
        ids_applicable_components=applicable, ids_passed_components=passed,
        ids_component_pass_rate=passed / applicable if applicable else None,
        ids_note='Information requirements only; does not certify recognition or engineering correctness.',
        opening_relations=relations,
        passed=not issues and not geometry_errors and all(r['opening_and_wall_valid'] for r in relations) and ids_passed and len(meshes) > 0)
    dump_json(out / 'meshes.json', meshes)
    dump_json(out / 'validation.json', summary)
    return summary


def mesh_figure(meshes, selected=None):
    import plotly.graph_objects as go
    fig = go.Figure()
    seen = set()
    for m in meshes:
        if selected is not None and m['category'] not in selected:
            continue
        v, f = np.array(m['vertices_m']), np.array(m['faces'])
        fig.add_trace(go.Mesh3d(x=v[:, 0], y=v[:, 1], z=v[:, 2], i=f[:, 0], j=f[:, 1], k=f[:, 2],
            name=m['category'], legendgroup=m['category'], color=COLORS[m['category']], opacity=.45 if m['category'] == 'slab' else .88,
            hovertemplate=f'{m["label"]} / {m["category"]}<br>{m["guid"]}<extra></extra>', showlegend=m['category'] not in seen))
        seen.add(m['category'])
    fig.update_layout(height=600, margin=dict(l=0, r=0, t=0, b=0), paper_bgcolor='white',
        scene=dict(aspectmode='data', xaxis_title='X (m)', yaxis_title='Y (m)', zaxis_title='Z (m)',
                   camera=dict(eye=dict(x=.9,y=-1.1,z=.8))),
        legend=dict(orientation='h',y=0), uirevision='ifc-model-v2')
    return fig
