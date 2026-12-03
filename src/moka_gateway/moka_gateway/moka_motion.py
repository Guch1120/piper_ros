"""モカの目標を MoveIt の制約へ変換する。"""

import math

from geometry_msgs.msg import Pose, Quaternion
from moveit_msgs.action import MoveGroup
from moveit_msgs.msg import Constraints, JointConstraint, OrientationConstraint, PositionConstraint
from shape_msgs.msg import SolidPrimitive


def vector(value, size):
    if not isinstance(value, list) or len(value) != size:
        raise ValueError('invalid_vector')
    if not all(type(item) in (int, float) and math.isfinite(item) for item in value):
        raise ValueError('invalid_number')
    return value


def quaternion_product(left, right):
    x, y, z, w = left
    a, b, c, d = right
    return (
        w*a + x*d + y*c - z*b,
        w*b - x*c + y*d + z*a,
        w*c + x*b - y*a + z*d,
        w*d - x*a - y*b - z*c,
    )


def make_goal(path, data, transform=None, measured=None):
    goal = MoveGroup.Goal()
    request = goal.request
    request.group_name = 'arm'
    request.allowed_planning_time = 3.0
    request.num_planning_attempts = 1
    request.max_velocity_scaling_factor = 1.0
    request.max_acceleration_scaling_factor = 1.0
    constraints = Constraints()
    if path == '/arm/pose':
        xyz = vector(data['translation_m'], 3)
        xyzw = vector(data.get('rotation_xyzw', [0, 0, 0, 1]), 4)
        if not math.isclose(math.hypot(*xyzw), 1.0, abs_tol=0.001):
            raise ValueError('invalid_quaternion')
        q = transform.rotation
        base_rotation = (q.x, q.y, q.z, q.w)
        rotated = quaternion_product(
            quaternion_product(base_rotation, (*xyz, 0.0)), (-q.x, -q.y, -q.z, q.w)
        )
        x, y, z, w = quaternion_product(base_rotation, xyzw)
        rotation = Quaternion(x=x, y=y, z=z, w=w)
        position = PositionConstraint()
        orientation = OrientationConstraint()
        for constraint in (position, orientation):
            constraint.header.frame_id = 'base_link'
            constraint.link_name = 'link6'
            constraint.weight = 1.0
        pose = Pose(orientation=Quaternion(w=1.0))
        pose.position.x = transform.translation.x + rotated[0]
        pose.position.y = transform.translation.y + rotated[1]
        pose.position.z = transform.translation.z + rotated[2]
        position.constraint_region.primitives.append(
            SolidPrimitive(type=SolidPrimitive.SPHERE, dimensions=[0.005])
        )
        position.constraint_region.primitive_poses.append(pose)
        orientation.orientation = rotation
        orientation.absolute_x_axis_tolerance = 0.03
        orientation.absolute_y_axis_tolerance = 0.03
        orientation.absolute_z_axis_tolerance = 0.03
        constraints.position_constraints.append(position)
        constraints.orientation_constraints.append(orientation)
    else:
        if path == '/arm/gripper':
            opening = vector([data['opening']], 1)[0]
            if not 0 <= opening <= 1:
                raise ValueError('invalid_opening')
            names, positions = ['joint7'], [0.099 * opening]
            request.group_name = 'gripper'
        else:
            deltas = vector(data['delta_rad'], 6)
            names = [f'joint{i}' for i in range(1, 7)]
            positions = [measured[name] + delta for name, delta in zip(names, deltas)]
            if not all(math.isfinite(value) for value in positions):
                raise ValueError("invalid_joint_target")
        for name, position in zip(names, positions):
            constraints.joint_constraints.append(JointConstraint(
                joint_name=name, position=float(position),
                tolerance_above=0.002, tolerance_below=0.002, weight=1.0,
            ))
    request.goal_constraints.append(constraints)
    return goal
