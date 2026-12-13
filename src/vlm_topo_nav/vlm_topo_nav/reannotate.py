"""事後処理: 保存済みの画像に SAM3 をかけ直して、目印と床の割合を地図に追記する。

SAM3 サーバを立ち上げずに地図を作ってしまったとき (description に "(SAM3: no result ...)" と入る) のための道具。
画像だけなので、深度が無く、目印の 3D 位置 (pos_robot / pos_odom) は入らない。名前・スコア・画像上の重心だけ。
ノードの照合 (目印の見えた / 見えなかった) には、これで足りる。

探す名前: ノードの not_found (VLM が挙げて、SAM3 で見つからなかった名前) と、すでにある目印の名前。
           プロンプトは最大 10 (床を含む)。

  python3 -m vlm_topo_nav.reannotate <地図のフォルダ> --grpc-dir <sam3/grpc_sam3> [--host localhost --port 50051]
元の地図は graph.json.pre_sam3 に残す (最初の 1 回だけ)。何度でもやり直せる (毎回、元から作る)。
SAM3 の gRPC クライアントは grpcio が要るので、SAM3 サーバのイメージ (sam3-cpu-server:local) の中で動かすのが楽。
"""
import argparse
import os
import re
import shutil
import sys
import time

from vlm_topo_nav import labeling
from vlm_topo_nav.graph import Landmark, TopoGraph

SAM3_NOTE = re.compile(r'\s*\(SAM3: [^)]*\)')
MAX_PROMPTS = 10


def node_prompts(node, floor: str):
    names = []
    for n in list(node.not_found) + [lm.name for lm in node.landmarks]:
        n = labeling.normalize_name(n)
        if n and n != floor and n not in names:
            names.append(n)
    return names[:MAX_PROMPTS - 1]


def reannotate_node(node, objs, width, height, names, floor, min_score=0.3):
    """SAM3 の検出 objs (bridge の JSON と同じ形の dict の配列) で、ノードの目印・見つからなかった名前・床の割合を更新する。"""
    prompts = names + [floor]
    agg = labeling.aggregate_detections([objs], prompts, min_score)
    node.landmarks = [Landmark(name=n, score=round(agg[n]['score'], 3), centroid_px=agg[n].get('centroid'),
                               area_frac=round(agg[n].get('area', 0) / float(max(width * height, 1)), 4),
                               count=agg[n].get('count', 1)) for n in names if n in agg]
    node.not_found = [n for n in names if n not in agg]
    node.floor_ratio = labeling.floor_ratio([objs], floor, width, height)
    node.description = SAM3_NOTE.sub('', node.description or '').strip()


def to_objs(result):
    return [{'prompt': o.prompt, 'score': float(o.score), 'centroid': [float(o.centroid_x), float(o.centroid_y)],
             'area': int(o.area), 'pos': None} for o in result.objects]


def segment_wait(client, img, prompts, nid, wait, source='reannotate'):
    """検出が出るまで同じ画像を送り続ける (wait 秒まで)。SAM3 サーバが MODE=hybrid のとき、最初の約 5 秒は
    「検出 0 個」を返し、そのあとの最初の結果が SAM3 によるもの。wait=0 なら 1 回だけ。"""
    t0 = time.time()
    first = True
    while True:
        res = client.segment(img, prompts, source='%s_n%d' % (source, nid), reset=first)
        first = False
        if res.objects or time.time() - t0 >= wait:
            return res
        time.sleep(0.4)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('map_dir')
    ap.add_argument('--grpc-dir', required=True, help='sam3/grpc_sam3 (sam3_client.py と *_pb2.py がある所)')
    ap.add_argument('--host', default='localhost')
    ap.add_argument('--port', type=int, default=50051)
    ap.add_argument('--floor', default='floor')
    ap.add_argument('--min-score', type=float, default=0.3)
    ap.add_argument('--timeout', type=float, default=60.0)
    ap.add_argument('--wait', type=float, default=0.0, help='検出が出るまで待つ秒数 (hybrid サーバなら 15)')
    a = ap.parse_args(argv)
    sys.path.insert(0, a.grpc_dir)
    import cv2
    from sam3_client import Sam3Client

    path = os.path.join(a.map_dir, 'graph.json')
    backup = path + '.pre_sam3'
    if not os.path.exists(backup):
        shutil.copy2(path, backup)
    g = TopoGraph.load(backup)
    client = Sam3Client(a.host, a.port, timeout=a.timeout)
    floor = labeling.normalize_name(a.floor)
    total = 0
    for nid in sorted(g.nodes):
        node = g.nodes[nid]
        img = cv2.imread(os.path.join(a.map_dir, node.image)) if node.image else None
        names = node_prompts(node, floor)
        if img is None or not names:
            print('node %d: 画像か名前が無いので飛ばします' % nid)
            continue
        res = segment_wait(client, img, names + [floor], nid, a.wait)
        h, w = img.shape[:2]
        reannotate_node(node, to_objs(res), w, h, names, floor, a.min_score)
        total += len(node.landmarks)
        print('node %2d: 見つかった %-40s 見つからず %-30s 床 %s  (%.0f ms)' % (
            nid, ','.join(lm.name for lm in node.landmarks) or '-', ','.join(node.not_found) or '-',
            node.floor_ratio, res.inference_ms))
    g.save(path)
    client.close()
    print('完了: 目印 %d 個を追記しました (元: %s)' % (total, backup))


if __name__ == '__main__':
    main()
