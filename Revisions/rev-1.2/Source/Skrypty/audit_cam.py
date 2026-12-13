#!/usr/bin/python3
"""Read-only independent Gerbonara audit of the PiStormX500 CAM export.

Only the requested JSON report is written.  KiCad and fabrication inputs are
hashed before and after reading; this script never invokes KiCad CLI or SaveBoard.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
import math
from pathlib import Path
import re
import sys
import warnings

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEPENDENCIES = str(PROJECT_ROOT / 'agents/mechanics/render_dependencies')
sys.path.insert(0, DEPENDENCIES)
import pcbnew
from gerbonara import GerberFile, ExcellonFile, MM

BASE = Path(__file__).resolve().parents[2]
FROZEN_SHA256 = None
EXPECTED_SUFFIXES = {
    '-F_Cu.gtl': ('Copper', 'L1', 'Top'),
    '-B_Cu.gbl': ('Copper', 'L2', 'Bot'),
    '-F_Mask.gts': ('Soldermask', 'Top'),
    '-B_Mask.gbs': ('Soldermask', 'Bot'),
    '-F_Silkscreen.gto': ('Legend', 'Top'),
    '-B_Silkscreen.gbo': ('Legend', 'Bot'),
    '-Edge_Cuts.gm1': ('Profile', 'NP'),
    '-PTH.drl': ('Plated', '1', '2', 'PTH'),
    '-NPTH.drl': ('NonPlated', '1', '2', 'NPTH'),
}

def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def digest_rows(rows):
    payload=json.dumps(sorted(rows),separators=(',',':'),ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()

def mm(point):
    return [pcbnew.ToMM(point.x),pcbnew.ToMM(point.y)]

def cam_nm(x,y):
    """Map CAM coordinates back to PCB nanometres: X'=X, Y'=-Y."""
    return (int(round(x*1e6)),int(round(-y*1e6)))

def segment_key(a,b,width,net=''):
    a,b=sorted((tuple(a),tuple(b)))
    return a+b+(int(width),net)

def compare_multisets(expected,actual):
    want,have=Counter(expected),Counter(actual)
    missing=list((want-have).elements());extra=list((have-want).elements())
    return {
        'passed':not missing and not extra,
        'expected_count':len(expected),'actual_count':len(actual),
        'expected_canonical_sha256':digest_rows(expected),
        'actual_canonical_sha256':digest_rows(actual),
        'missing':missing,'extra':extra,
    }

def main(args):
    board_path=Path(args.board);cam_dir=Path(args.cam_dir)
    stem=board_path.stem
    EXPECTED={stem+suffix:function for suffix,function in EXPECTED_SUFFIXES.items()}
    spec_path=Path(args.mechanical_spec)
    spec=json.loads(spec_path.read_text())
    expected_vertices={tuple(int(round(c*1e6)) for c in xy) for xy in spec['native_KiCad_mm']['outline_vertices']}
    expected_edge_count=len(spec['native_KiCad_mm']['outline_vertices'])
    actual_files={p.name for p in cam_dir.iterdir() if p.is_file()}
    report={
        'audit_utc':datetime.now(timezone.utc).isoformat(),
        'auditor':'Gerbonara independent parser compared with read-only pcbnew board geometry',
        'gerbonara_version':importlib.metadata.version('gerbonara'),
        'kicad_version':pcbnew.Version(),
        'board':str(board_path),'cam_directory':str(cam_dir),
        'expected_board_sha256':args.expected_board_sha256,
        'mechanical_spec':str(spec_path),'mechanical_spec_sha256':sha(spec_path),
        'mounting_frame':spec['coordinate_transform'],
        'board_sha256':sha(board_path),
        'coordinate_mapping':{'cam_x':'PCB_x','cam_y':'-PCB_y',
            'gerber_precision_mm':0.000001,'drill_precision_mm':0.001,
            'drill_coordinate_tolerance_mm_per_axis':0.000500001},
        'required_files':sorted(EXPECTED),
        'missing_files':sorted(set(EXPECTED)-actual_files),
        'unexpected_files':sorted(actual_files-set(EXPECTED)),
        'files':{},'parser_warnings':[],'checks':{},
    }
    checks=report['checks']
    checks['frozen_board_hash_matches']=report['board_sha256']==args.expected_board_sha256
    checks['exactly_nine_required_cam_files']=not report['missing_files'] and not report['unexpected_files']
    if not checks['exactly_nine_required_cam_files']:
        report['passed']=False
        return report
    before={name:sha(cam_dir/name) for name in EXPECTED}
    board=pcbnew.LoadBoard(str(board_path))
    checks['two_copper_layers']=board.GetCopperLayerCount()==2
    aux_origin=mm(board.GetDesignSettings().GetAuxOrigin())
    report['coordinate_mapping']['pcb_auxiliary_origin_mm']=aux_origin
    checks['original_absolute_origin']=aux_origin==[0.0,0.0]

    parsed={};foreign=[]
    for name,function in EXPECTED.items():
        path=cam_dir/name;raw=path.read_text()
        if re.search(r'pistorm\s*x?\s*600|amiga\s*600',raw,re.I):foreign.append(name)
        with warnings.catch_warnings(record=True) as captured:
            warnings.simplefilter('always')
            obj=(ExcellonFile if path.suffix=='.drl' else GerberFile).open(path)
        for w in captured:
            report['parser_warnings'].append({'file':name,'category':w.category.__name__,'message':str(w.message)})
        parsed[name]=obj
        entry={'sha256':before[name],'bytes':path.stat().st_size,
            'parsed_objects':len(obj.objects),
            'object_types':dict(Counter(type(o).__name__ for o in obj.objects)),
            'expected_file_function':list(function),
            'all_objects_metric':all(o.unit==MM for o in obj.objects)}
        if path.suffix=='.drl':
            match=re.search(r'^; #@! TF\.FileFunction,([^\r\n]+)$',raw,re.M)
            actual_function=tuple(match.group(1).split(',')) if match else ()
            entry['actual_file_function']=list(actual_function)
            entry['function_matches']=actual_function==function
            entry['absolute_metric_header']=('G90' in raw.splitlines() and 'METRIC' in raw.splitlines())
        else:
            entry['file_attributes']={key:list(value) for key,value in obj.file_attrs.items()}
            actual_function=obj.file_attrs.get('.FileFunction',())
            entry['function_matches']=actual_function==function
            entry['project_matches']=obj.file_attrs.get('.ProjectId',())[0:1]==(stem,)
            entry['original_coordinates_attribute']=obj.file_attrs.get('.SameCoordinates')==('Original',)
            entry['bounding_box_cam_mm']=obj.bounding_box(MM)
        report['files'][name]=entry
    checks['all_file_functions_match']=all(v['function_matches'] for v in report['files'].values())
    checks['all_parsed_objects_metric']=all(v['all_objects_metric'] for v in report['files'].values())
    checks['all_gerber_project_ids_are_A500']=all(v.get('project_matches',True) for v in report['files'].values())
    checks['all_gerber_original_coordinates']=all(v.get('original_coordinates_attribute',True) for v in report['files'].values())
    checks['both_drills_absolute_metric']=all(report['files'][n]['absolute_metric_header'] for n in EXPECTED if n.endswith('.drl'))
    checks['no_A600_identifiers']=not foreign
    report['foreign_A600_identifier_files']=foreign
    checks['no_unrecognized_parser_warnings']=all('G90 header statement found after end of header' in w['message'] for w in report['parser_warnings'])
    report['parser_warning_note']='Gerbonara warns that KiCad places G90 after the Excellon header terminator; both drills declare absolute coordinates. Every parsed hole is independently matched to the board below.'

    pcb_tracks=list(board.GetTracks())
    vias=[t for t in pcb_tracks if isinstance(t,pcbnew.PCB_VIA)]
    segments=[t for t in pcb_tracks if t.GetClass()=='PCB_TRACK']
    checks['only_straight_tracks_and_through_vias']=len(vias)+len(segments)==len(pcb_tracks) and all(v.GetViaType()==pcbnew.VIATYPE_THROUGH for v in vias)
    report['tracks']={};report['via_copper']={};report['component_pad_positions']={}
    for layer,name in [(pcbnew.F_Cu,stem+'-F_Cu.gtl'),(pcbnew.B_Cu,stem+'-B_Cu.gbl')]:
        layer_name=board.GetLayerName(layer);gerber=parsed[name]
        want=[segment_key((t.GetStart().x,t.GetStart().y),(t.GetEnd().x,t.GetEnd().y),t.GetWidth(),t.GetNetname()) for t in segments if t.GetLayer()==layer]
        lines=[o for o in gerber.objects if type(o).__name__=='Line']
        have=[segment_key(cam_nm(o.x1,o.y1),cam_nm(o.x2,o.y2),round(o.aperture.diameter*1e6),o.attrs.get('.N',('',))[0]) for o in lines]
        report['tracks'][layer_name]=compare_multisets(want,have)
        report['tracks'][layer_name]['checks']='All endpoints, widths and X2 net names; endpoint order ignored; exact comparison at Gerber1 nm precision.'
        checks[layer_name+'_all_track_segments_match']=report['tracks'][layer_name]['passed']
        checks[layer_name+'_conductor_apertures_valid']=all(dict(o.aperture.attrs or ()).get('.AperFunction')==('Conductor',) and o.polarity_dark for o in lines)
        actual_via_flashes=[o for o in gerber.objects if type(o).__name__=='Flash' and dict(o.aperture.attrs or ()).get('.AperFunction')==('ViaPad',)]
        want=[(v.GetPosition().x,v.GetPosition().y,v.GetWidth(layer),v.GetNetname()) for v in vias if v.IsOnLayer(layer)]
        have=[cam_nm(o.x,o.y)+(round(o.aperture.diameter*1e6),o.attrs.get('.N',('',))[0]) for o in actual_via_flashes]
        report['via_copper'][layer_name]=compare_multisets(want,have)
        checks[layer_name+'_all_via_pads_match']=report['via_copper'][layer_name]['passed']
        want=[]
        for footprint in board.GetFootprints():
            for p in footprint.Pads():
                if p.GetAttribute()!=pcbnew.PAD_ATTRIB_NPTH and p.IsOnLayer(layer):
                    want.append((footprint.GetReference(),p.GetNumber(),p.GetPosition().x,p.GetPosition().y,p.GetNetname()))
        have=[]
        for o in gerber.objects:
            if type(o).__name__=='Flash' and '.P' in o.attrs:
                ref,pad=o.attrs['.P'][:2]
                have.append((ref,pad)+cam_nm(o.x,o.y)+(o.attrs.get('.N',('',))[0],))
        report['component_pad_positions'][layer_name]=compare_multisets(want,have)
        checks[layer_name+'_component_pad_positions_and_nets_match']=report['component_pad_positions'][layer_name]['passed']

    expected_holes={'PTH':[],'NPTH':[]}
    for via in vias:
        expected_holes['PTH'].append({'source':'via','uuid':via.m_Uuid.AsString(),'net':via.GetNetname(),
            'pcb_xy_mm':mm(via.GetPosition()),'diameter_mm':pcbnew.ToMM(via.GetDrill())})
    for footprint in board.GetFootprints():
        for p in footprint.Pads():
            size=p.GetDrillSize()
            if size.x<=0:continue
            category='NPTH' if p.GetAttribute()==pcbnew.PAD_ATTRIB_NPTH else 'PTH'
            expected_holes[category].append({'source':'component','reference':footprint.GetReference(),
                'pad':p.GetNumber(),'uuid':p.m_Uuid.AsString(),'net':p.GetNetname(),
                'pcb_xy_mm':mm(p.GetPosition()),'diameter_mm':pcbnew.ToMM(size.x),'round':size.x==size.y})
    report['drill']={}
    for category,name in [('PTH',stem+'-PTH.drl'),('NPTH',stem+'-NPTH.drl')]:
        objects=parsed[name].objects
        holes=[o for o in objects if type(o).__name__=='Flash']
        remaining=set(range(len(holes)));matches=[];missing=[];ambiguous=[]
        for expected_hole in expected_holes[category]:
            x,y=expected_hole['pcb_xy_mm'];d=expected_hole['diameter_mm']
            candidates=[j for j in remaining if abs(holes[j].x-x)<=0.000500001 and abs(-holes[j].y-y)<=0.000500001 and abs(holes[j].aperture.diameter-d)<=1e-9]
            if not candidates:
                missing.append(expected_hole);continue
            if len(candidates)>1:ambiguous.append({'hole':expected_hole,'candidate_indices':candidates})
            j=min(candidates,key=lambda j:(holes[j].x-x)**2+(-holes[j].y-y)**2)
            remaining.remove(j);actual=holes[j]
            dx,dy=actual.x-x,-actual.y-y
            matches.append({**expected_hole,'cam_xy_mm':[actual.x,actual.y],
                'cam_diameter_mm':actual.aperture.diameter,'pcb_axis_error_mm':[dx,dy],
                'position_error_mm':math.hypot(dx,dy)})
        result={'expected_count':len(expected_holes[category]),'actual_count':len(objects),
            'matched_count':len(matches),'missing':missing,
            'extra':[{'cam_xy_mm':[holes[j].x,holes[j].y],'diameter_mm':holes[j].aperture.diameter} for j in sorted(remaining)],
            'ambiguous':ambiguous,'diameter_histogram_mm':dict(sorted(Counter(f'{o.aperture.diameter:.3f}' for o in holes).items())),
            'max_coordinate_error_mm':max((max(abs(v) for v in m['pcb_axis_error_mm']) for m in matches),default=0),
            'max_position_error_mm':max((m['position_error_mm'] for m in matches),default=0),
            'all_holes':matches}
        result['passed']=not missing and not remaining and not ambiguous and len(holes)==len(objects) and all(h.get('round',True) for h in expected_holes[category])
        report['drill'][category]=result
        checks[category+'_all_positions_and_diameters_match']=result['passed']

    pcb_edges=[g for g in board.GetDrawings() if g.GetLayer()==pcbnew.Edge_Cuts]
    cam_edges=parsed[stem+'-Edge_Cuts.gm1'].objects
    checks['outline_only_straight_segments']=all(g.GetShape()==pcbnew.SHAPE_T_SEGMENT for g in pcb_edges) and all(type(o).__name__=='Line' for o in cam_edges)
    want=[segment_key((g.GetStart().x,g.GetStart().y),(g.GetEnd().x,g.GetEnd().y),g.GetWidth()) for g in pcb_edges]
    have=[segment_key(cam_nm(o.x1,o.y1),cam_nm(o.x2,o.y2),round(o.aperture.diameter*1e6)) for o in cam_edges]
    outline=compare_multisets(want,have)
    vertices=Counter(v for edge in want for v in [edge[0:2],edge[2:4]])
    xs=[v[0]/1e6 for v in vertices];ys=[v[1]/1e6 for v in vertices]
    bounds=[min(xs),min(ys),max(xs),max(ys)]
    adjacency={v:set() for v in vertices}
    for edge in want:
        adjacency[edge[0:2]].add(edge[2:4])
        adjacency[edge[2:4]].add(edge[0:2])
    reached=set()
    pending=[next(iter(vertices))] if vertices else []
    while pending:
        vertex=pending.pop()
        if vertex not in reached:
            reached.add(vertex);pending.extend(adjacency[vertex]-reached)
    closed_L=(len(want)==expected_edge_count and len(vertices)==expected_edge_count and all(c==2 for c in vertices.values())
              and set(vertices)==expected_vertices and reached==set(vertices)
              and all(e[0]==e[2] or e[1]==e[3] or abs(e[0]-e[2])==abs(e[1]-e[3]) for e in want))
    outline.update({'pcb_centerline_bounds_mm':bounds,
        'cam_centerline_bounds_mm':[bounds[0],-bounds[3],bounds[2],-bounds[1]],
        'width_mm':bounds[2]-bounds[0],'height_mm':bounds[3]-bounds[1],
        'vertices_pcb_mm':[[x/1e6,y/1e6] for x,y in sorted(vertices)],
        'closed_single_L':closed_L,
        'portrait_width_mm':bounds[3]-bounds[1],
        'portrait_height_mm':bounds[2]-bounds[0],
        'internal_cutouts':0 if closed_L else None})
    report['outline']=outline
    checks['outline_segments_widths_and_origin_match']=outline['passed']
    checks['outline_is_frozen_REV1_1_closed_L']=outline['closed_single_L']
    checks['all_artwork_within_outline_bounding_box']=True
    for name,entry in report['files'].items():
        if name.endswith('.drl') or name.endswith('.gm1'):continue
        (x0,y0),(x1,y1)=entry['bounding_box_cam_mm']
        inside=x0>=bounds[0]-1e-6 and x1<=bounds[2]+1e-6 and y0>=-bounds[3]-1e-6 and y1<=-bounds[1]+1e-6
        entry['within_A500_board_outline_bounding_box']=inside
        checks['all_artwork_within_outline_bounding_box'] &= inside
    report['actual_counts']={
        'footprints':len(list(board.GetFootprints())),
        'tracks_total':len(segments),
        'tracks_F_Cu':sum(t.GetLayer()==pcbnew.F_Cu for t in segments),
        'tracks_B_Cu':sum(t.GetLayer()==pcbnew.B_Cu for t in segments),
        'vias':len(vias),'PTH_holes':len(expected_holes['PTH']),
        'NPTH_holes':len(expected_holes['NPTH']),
        'holes_total':sum(map(len,expected_holes.values())),
        'outline_segments':len(pcb_edges),'fabrication_files':len(actual_files),
    }
    after={name:sha(cam_dir/name) for name in EXPECTED}
    checks['cam_inputs_unchanged_by_audit']=after==before
    checks['mechanical_spec_unchanged_by_audit']=sha(spec_path)==report['mechanical_spec_sha256']
    report['board_sha256_after']=sha(board_path)
    checks['board_input_unchanged_by_audit']=report['board_sha256_after']==report['board_sha256']
    report['scope_note']='Independent geometry equality of all copper track segments, all via copper flashes, component-pad positions/net labels, all drill coordinates/diameters, and the frozen REV1.1 braced L outline. All seven Gerbers identify the source PCB stem and all artwork bounding boxes fit the board bounding box. This export audit does not replace native DRC, certify manufacturing process limits, or approve the inherited 0.10mm component annular ring.'
    report['passed']=all(checks.values())
    return report

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--board',required=True)
    parser.add_argument('--cam-dir',required=True)
    parser.add_argument('--expected-board-sha256',required=True)
    parser.add_argument('--mechanical-spec',required=True)
    parser.add_argument('--output',default=str(Path(__file__).with_name('cam_audit.json')))
    args=parser.parse_args()
    report=main(args)
    output=Path(args.output);output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(json.dumps(report,indent=2,ensure_ascii=False)+'\n')
    print(json.dumps({'passed':report['passed'],'report':str(output),
        'actual_counts':report.get('actual_counts'),
        'failed_checks':[k for k,v in report['checks'].items() if not v]},indent=2))
    sys.exit(0 if report['passed'] else 1)
