from django.contrib import admin

from .models import Attempt, Completion, Membership, Mission, Room, TargetVersion


class RecordAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(Room)
class RoomAdmin(RecordAdmin):
    list_display = ("name", "kind", "owner", "closed", "created_at")
    search_fields = ("name", "owner__username")


@admin.register(Mission)
class MissionAdmin(RecordAdmin):
    list_display = ("title", "room", "gps_enabled", "closed", "created_at")
    search_fields = ("title", "room__name")


@admin.register(Attempt)
class AttemptAdmin(RecordAdmin):
    list_display = ("id", "verdict", "review_verdict", "created_at")
    list_filter = ("verdict", "review_verdict")
    exclude = ("image", "fingerprint")


admin.site.register((Completion, Membership, TargetVersion), RecordAdmin)
