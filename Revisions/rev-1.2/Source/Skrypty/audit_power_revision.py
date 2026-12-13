#!/usr/bin/python3
"""Read-only audit of a local AMS1117 power revision against its approved PCB.

Run with the KiCad Python interpreter. Native DRC remains the authority for full
copper connectivity, clearance and schematic parity; this independent comparison
checks the scope of the edit and physical component pin assignments.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import pcbnew

POWER = {'+5V', '+3.3V', 'GND'}
EDITABLE_REFS = {'U2', 'U3', 'C1', 'C2'}

def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def xy(p):
    return [int(p.x), int(p.y)]

def mm(p):
    return [round(p.x / 1e6, 6), round(p.y / 1e6, 6)]

def canonical(v):
    return json.dumps(v, sort_keys=True, separators=(',', ':'), ensure_ascii=False)

def pad_record(p):
    return {'number':p.GetNumber(), 'net':p.GetNetname(),
            'position_nm':xy(p.GetPosition()), 'size_nm':xy(p.GetSize()),
            'drill_nm':xy(p.GetDrillSize()), 'shape':int(p.GetShape()),
            'attribute':int(p.GetAttribute()),
            'orientation_deg':round(p.GetOrientationDegrees(), 8),
            'layers':list(p.GetLayerSet().Seq())}

def fp_record(f):
    return {'position_nm':xy(f.GetPosition()), 'layer':f.GetLayer(),
            'orientation_deg':round(f.GetOrientationDegrees(), 8),
            'value':f.GetValue(), 'library_id':str(f.GetFPIDAsString()),
            'pads':sorted([pad_record(p) for p in f.Pads()], key=canonical)}

def track_record(t):
    if isinstance(t, pcbnew.PCB_VIA):
        return {'kind':'via', 'net':t.GetNetname(), 'position_nm':xy(t.GetPosition()),
                'width_F_nm':t.GetWidth(pcbnew.F_Cu),
                'width_B_nm':t.GetWidth(pcbnew.B_Cu), 'drill_nm':t.GetDrill(),
                'layers':list(t.GetLayerSet().Seq()), 'type':int(t.GetViaType())}
    a,b=sorted([xy(t.GetStart()),xy(t.GetEnd())])
    r={'kind':t.GetClass(), 'net':t.GetNetname(), 'layer':t.GetLayer(),
       'start_nm':a, 'end_nm':b, 'width_nm':t.GetWidth()}
    if t.GetClass()=='PCB_ARC':r['mid_nm']=xy(t.GetMid())
    return r

def edge_record(e):
    r={'shape':int(e.GetShape()), 'start_nm':xy(e.GetStart()),
       'end_nm':xy(e.GetEnd()), 'width_nm':e.GetWidth()}
    if e.GetShape()==pcbnew.SHAPE_T_ARC:r['mid_nm']=xy(e.GetArcMid())
    return r

def compare_records(old, new):
    oc,nc=Counter(map(canonical,old)),Counter(map(canonical,new))
    removed=[json.loads(x) for x in (oc-nc).elements()]
    added=[json.loads(x) for x in (nc-oc).elements()]
    return {'equal':not removed and not added, 'old_count':len(old),
            'new_count':len(new), 'removed':removed, 'added':added}

def pad_map(f):
    return sorted([(p.GetNumber(),p.GetNetname()) for p in f.Pads()])

def track_bounds(records):
    pts=[]
    for r in records:
        for k in ['position_nm','start_nm','end_nm','mid_nm']:
            if k in r:pts.append(r[k])
    if not pts:return None
    return [[min(p[i] for p in pts)/1e6 for i in [0,1]],
            [max(p[i] for p in pts)/1e6 for i in [0,1]]]

def main(a):
    oldpath=Path(a.baseline);newpath=Path(a.board)
    initial={str(p):sha(p) for p in [oldpath,newpath]}
    old=pcbnew.LoadBoard(str(oldpath));new=pcbnew.LoadBoard(str(newpath))
    ofs={f.GetReference():f for f in old.GetFootprints()}
    nfs={f.GetReference():f for f in new.GetFootprints()}
    oldtracks=[track_record(t) for t in old.GetTracks()]
    newtracks=[track_record(t) for t in new.GetTracks()]
    checks={}
    report={'audit_utc':datetime.now(timezone.utc).isoformat(),
            'baseline':str(oldpath), 'baseline_sha256':initial[str(oldpath)],
            'board':str(newpath), 'board_sha256':initial[str(newpath)],
            'kicad_version':pcbnew.Version(), 'checks':checks,
            'limitations':'This comparison does not measure regulator temperature or load. Full native DRC is required for all copper connectivity/clearance and schematic parity.'}
    checks['approved_baseline_hash_matches']=initial[str(oldpath)]==a.baseline_sha256
    checks['only_U3_footprint_removed']=set(ofs)-set(nfs)=={'U3'} and not(set(nfs)-set(ofs))
    checks['one_AMS1117_regulator']=len([f for f in nfs.values() if 'AMS1117' in f.GetValue().upper()])==1 and nfs['U2'].GetValue()=='AMS1117-3.3'
    checks['U2_all_four_pad_nets_correct']=pad_map(nfs['U2'])==[('1','GND'),('2','+3.3V'),('2','+3.3V'),('3','+5V')]
    checks['U2_SOT223_tab_pin2_footprint']='SOT-223-3_TabPin2' in str(nfs['U2'].GetFPIDAsString())
    checks['C2_positive_pad1_to_3V3']=pad_map(nfs['C2'])==[('1','+3.3V'),('2','GND')]
    checks['C2_caseA_tantalum_footprint']='3216-18_Kemet-A' in str(nfs['C2'].GetFPIDAsString())
    checks['C2_22uF_10V_value']='22' in nfs['C2'].GetValue() and '10V' in nfs['C2'].GetValue().replace(' ','')
    checks['C1_input_capacitor_pinmap_preserved']=pad_map(ofs['C1'])==pad_map(nfs['C1']) and set(p.GetNetname() for p in nfs['C1'].Pads())=={'+5V','GND'}
    graphic_refs=set(a.allow_graphic_ref)
    checks['authorized_graphic_edits_have_no_electrical_pads']=all(
        r in ofs and r in nfs and not list(ofs[r].Pads()) and not list(nfs[r].Pads())
        for r in graphic_refs)
    report['authorized_graphic_edits']={r:{'before':fp_record(ofs[r]),'after':fp_record(nfs[r])}
                                       for r in sorted(graphic_refs) if r in ofs and r in nfs}
    changed={}
    for ref in sorted((set(ofs)&set(nfs))-EDITABLE_REFS-graphic_refs):
        br,ar=fp_record(ofs[ref]),fp_record(nfs[ref])
        if br!=ar:changed[ref]={'before':br,'after':ar}
    checks['all_unrelated_footprints_pads_nets_fixed']=not changed
    report['unrelated_footprint_changes']=changed
    report['component_changes']={r:{'before':fp_record(ofs[r]) if r in ofs else None,
                                    'after':fp_record(nfs[r]) if r in nfs else None}
                                 for r in sorted(EDITABLE_REFS)}
    signals=compare_records([r for r in oldtracks if r['net'] not in POWER],
                            [r for r in newtracks if r['net'] not in POWER])
    report['non_power_copper_comparison']=signals
    checks['all_non_power_tracks_and_vias_exactly_preserved']=signals['equal']
    power=compare_records([r for r in oldtracks if r['net'] in POWER],
                          [r for r in newtracks if r['net'] in POWER])
    report['power_copper_changes']=power
    report['power_change_endpoint_bounds_mm']=track_bounds(power['removed']+power['added'])
    outline=compare_records([edge_record(e) for e in old.GetDrawings() if e.GetLayer()==pcbnew.Edge_Cuts],
                             [edge_record(e) for e in new.GetDrawings() if e.GetLayer()==pcbnew.Edge_Cuts])
    checks['all_board_edges_arcs_and_cutouts_exactly_preserved']=outline['equal']
    report['outline_comparison']=outline
    checks['layer_count_preserved']=old.GetCopperLayerCount()==new.GetCopperLayerCount()==2
    checks['board_thickness_preserved']=old.GetDesignSettings().GetBoardThickness()==new.GetDesignSettings().GetBoardThickness()
    oldpro=oldpath.with_suffix('.kicad_pro');newpro=newpath.with_suffix('.kicad_pro')
    checks['project_rules_and_exclusions_byte_identical']=sha(oldpro)==sha(newpro)
    report['project_sha256']={'before':sha(oldpro),'after':sha(newpro)}
    # A change to the polygon's filled result after adding pads is expected.
    # Original zone definitions and net assignments must nevertheless be retained.
    oz={z.m_Uuid.AsString():z for z in old.Zones()}
    nz={z.m_Uuid.AsString():z for z in new.Zones()}
    def zone_rec(z):
        z.CalculateFilledArea()
        return {'uuid':z.m_Uuid.AsString(),'name':z.GetZoneName(),'net':z.GetNetname(),
                'layers':list(z.GetLayerSet().Seq()),'rule_area':z.GetIsRuleArea(),
                'filled':z.IsFilled(),'outline_area_mm2':round(z.CalculateOutlineArea()/1e12,6),
                'filled_area_mm2_all_layers':round(z.GetFilledArea()/1e12,6)}
    report['zones']={'before':[zone_rec(z) for z in oz.values()],
                     'after':[zone_rec(z) for z in nz.values()]}
    added_zones=[z for k,z in nz.items() if k not in oz and not z.GetIsRuleArea()]
    checks['added_copper_zones_on_3V3_only']=bool(added_zones) and all(z.GetNetname()=='+3.3V' and z.IsFilled() for z in added_zones)
    checks['original_zone_UUIDs_and_nets_retained']=set(oz)<=set(nz) and all(oz[k].GetNetname()==nz[k].GetNetname() for k in oz if k in nz)
    report['new_heat_zones']=[zone_rec(z) for z in added_zones]
    # Exact pin positions and net assignments for all through-hole connectors.
    report['connector_pinmaps']={ref:[{'number':p.GetNumber(),'net':p.GetNetname(),
                                     'position_mm':mm(p.GetPosition())} for p in f.Pads()]
                               for ref,f in sorted(nfs.items()) if ref.startswith(('J','H'))}
    raw=newpath.read_text()
    checks['no_independent_obsolete_U3_silkscreen']='(gr_text "U3"' not in raw
    new.BuildConnectivity();conn=new.GetConnectivity()
    report['regulator_terminal_direct_track_contacts']=[
        {'pad':p.GetNumber(),'position_mm':mm(p.GetPosition()),'net':p.GetNetname(),
         'tracks_or_vias':len(conn.GetConnectedTracks(p)),
         'direct_component_pads':[(q.GetParentFootprint().GetReference(),q.GetNumber()) for q in conn.GetConnectedPads(p)]}
        for p in nfs['U2'].Pads()]
    checks['source_bytes_not_modified_by_audit']=all(sha(p)==h for p,h in initial.items())
    report['passed']=all(checks.values())
    Path(a.output).write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({'passed':report['passed'],'checks':checks,
                      'power_change_endpoint_bounds_mm':report['power_change_endpoint_bounds_mm'],
                      'new_heat_zones':report['new_heat_zones']},ensure_ascii=False,indent=2))
    return 0 if report['passed'] else 1

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--baseline',required=True);p.add_argument('--baseline-sha256',required=True)
    p.add_argument('--board',required=True);p.add_argument('--output',required=True)
    p.add_argument('--allow-graphic-ref',action='append',default=[])
    raise SystemExit(main(p.parse_args()))
