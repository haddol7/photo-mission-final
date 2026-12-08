from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path

from missions import web


urlpatterns = [
    path("", web.image_blog, name="image-blog"),
    path("rooms/new/", web.create_room_page, name="mission-room-new"),
    path("rooms/<int:room_id>/", web.room_page, name="mission-room"),
    path("rooms/<int:room_id>/targets/new/", web.create_target_page, name="mission-target-new"),
    path("rooms/<int:room_id>/progress/", web.progress_page, name="mission-progress"),
    path("rooms/<int:room_id>/<int:mission_id>/records/", web.mission_records, name="mission-records"),
    path("rooms/<int:room_id>/<int:mission_id>/hunt/<slug:mode>/", web.treasure_page, name="mission-treasure"),
    path("rooms/<int:room_id>/<int:mission_id>/settings/", web.mission_settings, name="mission-settings"),
    path("rooms/<int:room_id>/<int:mission_id>/<slug:purpose>/", web.camera_page, name="mission-camera"),
    path("records/", web.photo_records, name="photo-records"),
    path("records/<int:attempt_id>/", web.record_detail, name="record-detail"),
    path("accounts/login/", auth_views.LoginView.as_view(), name="login"),
    path("accounts/logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("admin/", admin.site.urls),
    path("api/v1/", include("missions.urls")),
]
