from vlm_topo_nav.graph import Pose2D, TopoGraph
from vlm_topo_nav.reannotate import node_prompts, reannotate_node


def _node():
    g = TopoGraph()
    n = g.add_node(Pose2D(0, 0, 0), place='plaza', description='A wide area. (SAM3: no result within 15s)')
    n.not_found = ['Steps', 'building', 'floor']
    return n


def test_prompts_exclude_floor_and_dedupe():
    n = _node()
    assert node_prompts(n, 'floor') == ['steps', 'building']


def test_reannotate_adds_landmarks_and_floor_ratio():
    n = _node()
    objs = [{'prompt': 'building', 'score': 0.8, 'centroid': [100.0, 50.0], 'area': 5000, 'pos': None},
            {'prompt': 'steps', 'score': 0.1, 'centroid': [10.0, 10.0], 'area': 10, 'pos': None},   # 低スコア
            {'prompt': 'floor', 'score': 0.9, 'centroid': [300.0, 300.0], 'area': 64000, 'pos': None}]
    reannotate_node(n, objs, 640, 360, ['steps', 'building'], 'floor')
    assert [lm.name for lm in n.landmarks] == ['building']
    assert n.landmarks[0].pos_odom is None and n.landmarks[0].centroid_px == [100.0, 50.0]
    assert n.not_found == ['steps']
    assert n.floor_ratio == round(64000 / (640 * 360), 3)
    assert 'SAM3' not in n.description and n.description == 'A wide area.'
