"""Keep IFC file validity distinct from architectural import completeness."""
from collections import Counter


def assess_recognition_quality(drawing, components):
    report=drawing.get('custom_object_recovery',{})
    source=report.get('source_class_counts') or drawing.get('conversion',{}).get('skipped_custom_classes',{})
    recovered=report.get('recovered_instance_class_counts',report.get('recovered_class_counts',{}))
    modeled=Counter(c['category'] for c in components if c.get('ifc_guid'))
    missing=[name for name,category in [('TCH_WALL','wall'),('TCH_COLUMN','column')]
             if source.get(name,0)>0 and not recovered.get(name,0) and not modeled[category]]
    if source.get('TCH_OPENING',0)>0 and not recovered.get('TCH_OPENING',0) and not any(modeled[c] for c in ('door','window','unknown')):
        missing.append('TCH_OPENING')
    return dict(status='partial' if missing else 'no_critical_class_loss_detected',
        missing_source_classes=missing,source_class_counts=source,recovered_class_counts=recovered,
        modeled_categories=dict(modeled),unrecovered_custom_object_count=report.get('unrecovered_count',0),
        note='Class-loss diagnostic only. Valid IFC geometry and recovered object counts do not measure recognition accuracy or completeness.')
