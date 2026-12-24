"""管理 API 的输出形状：组织成员行与项目成员行（只读）。"""

from rest_framework import serializers


class MembershipSerializer(serializers.Serializer):
    """组织成员行：user, email, first_name, last_name, role, role_source, approved_at, deleted_at。"""

    user = serializers.IntegerField(source='user_id', read_only=True)
    email = serializers.CharField(source='user.email', read_only=True)
    first_name = serializers.CharField(source='user.first_name', read_only=True)
    last_name = serializers.CharField(source='user.last_name', read_only=True)
    role = serializers.CharField(read_only=True)
    role_source = serializers.CharField(read_only=True)
    approved_at = serializers.DateTimeField(read_only=True, allow_null=True)
    deleted_at = serializers.DateTimeField(read_only=True, allow_null=True)


class ProjectMemberSerializer(serializers.Serializer):
    """项目成员行：id, user, email, enabled, created_at。"""

    id = serializers.IntegerField(source='pk', read_only=True)
    user = serializers.IntegerField(source='user_id', read_only=True)
    email = serializers.CharField(source='user.email', read_only=True)
    enabled = serializers.BooleanField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
