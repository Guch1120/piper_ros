"""CPU物体検出サーバーの SegmentImage 接続。"""

import io
import ipaddress
import math
import os

import grpc
from PIL import Image
from segment_overlay_pb2 import ImageRequest, MaskResponse


class Detector:
    def __init__(self, endpoint):
        address, port = endpoint.rsplit(':', 1)
        if not ipaddress.IPv4Address(address).is_loopback or not 1 <= int(port) <= 65535:
            raise ValueError('認識サーバーにはループバック IPv4 とポートを指定してください')
        self.channel = grpc.insecure_channel(
            endpoint, options=[('grpc.max_receive_message_length', 32 * 1024 * 1024)]
        )
        self.state = grpc.ChannelConnectivity.IDLE
        self.channel.subscribe(self.set_state, try_to_connect=True)
        self.segment = self.channel.unary_unary(
            '/segment_overlay.SegmentService/SegmentImage',
            request_serializer=ImageRequest.SerializeToString,
            response_deserializer=MaskResponse.FromString,
        )

    def set_state(self, state):
        self.state = state

    @property
    def ready(self):
        return self.state == grpc.ChannelConnectivity.READY

    def request(self, jpeg, labels):
        with Image.open(io.BytesIO(jpeg)) as image:
            width, height = image.size
        return self.segment.future(
            ImageRequest(image=jpeg, width=width, height=height, prompt=labels[0],
                         prompts=labels, source='moka'),
            timeout=20,
        )


def create_detectors():
    endpoints = {
        'hybrid': os.environ.get('MOKA_HYBRID_ENDPOINT', '127.0.0.1:50051'),
        'sam3': os.environ.get('MOKA_SAM3_ENDPOINT'),
        'yoloe': os.environ.get('MOKA_YOLOE_ENDPOINT'),
    }
    return {model: Detector(endpoint) for model, endpoint in endpoints.items() if endpoint}


def detection_result(response):
    objects = [
        dict(
            id=item.id, label=item.prompt, score=item.score,
            bbox_xywh=[item.bbox_x, item.bbox_y, item.bbox_w, item.bbox_h],
            centroid_xy=[item.centroid_x, item.centroid_y], mask_area_px=item.area,
        )
        for item in response.objects[:128]
        if all(math.isfinite(value) for value in (item.score, item.centroid_x, item.centroid_y))
    ]
    return dict(width=response.width, height=response.height, count=response.num_objects,
                inference_ms=response.inference_ms if math.isfinite(response.inference_ms) else None,
                objects=objects)
