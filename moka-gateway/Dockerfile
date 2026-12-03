ARG BASE_IMAGE=piper-ros-humble-dev:cpu
FROM ${BASE_IMAGE}

RUN apt-get update && apt-get install -y --no-install-recommends \
    ros-humble-moveit-msgs ros-humble-tf2-ros-py python3-pil python3-protobuf protobuf-compiler \
    && rm -rf /var/lib/apt/lists/*
RUN python3 -m pip install --no-cache-dir grpcio==1.76.0

WORKDIR /opt/moka
COPY src/moka_gateway ./src/moka_gateway
COPY moka-gateway/presence ./presence
COPY src/sam3_bridge/scripts/segment_overlay.proto ./protocol/
RUN protoc -I protocol --python_out=protocol protocol/segment_overlay.proto
ENV PYTHONPATH=/opt/moka/protocol
RUN bash -c 'source /opt/ros/humble/setup.bash && colcon build --packages-select moka_gateway'

ENV MOKA_TOKEN_FILE=/var/lib/moka/token
ENV MOKA_AUDIT_FILE=/var/lib/moka/audit.jsonl
CMD ["bash", "-c", "source /opt/ros/humble/setup.bash && source /opt/moka/install/setup.bash && exec /opt/moka/install/moka_gateway/lib/moka_gateway/moka_gateway"]
