from django.urls import path

from . import api, treasure, web


urlpatterns = [
    path("dashboard/", web.Dashboard.as_view()),
    path("rooms/<int:room_id>/ranking/", web.Ranking.as_view()),
    path("rooms/<int:room_id>/missions/<int:mission_id>/settings/", web.AppMissionSettings.as_view()),
    path("rooms/<int:room_id>/missions/<int:mission_id>/<slug:purpose>/relay/", web.AppCaptureRelay.as_view()),
    path("rooms/<int:room_id>/hunt/", treasure.RoomHunt.as_view()),
    path("missions/<int:mission_id>/treasure/", treasure.Editor.as_view()),
    path("missions/<int:mission_id>/radar/", treasure.Radar.as_view()),
    path("missions/<int:mission_id>/silhouette/", treasure.Silhouette.as_view(), name="treasure-silhouette"),
    path("auth/register/", api.Register.as_view()),
    path("auth/browser-register/", web.BrowserRegister.as_view(), name="browser-signup"),
    path("auth/login/", api.Login.as_view()),
    path("auth/logout/", api.Logout.as_view()),
    path("auth/me/", api.Me.as_view()),
    path("rooms/", api.Rooms.as_view()),
    path("rooms/join/", api.JoinRoom.as_view()),
    path("rooms/invitation/", api.PreviewInvitation.as_view()),
    path("rooms/<int:room_id>/missions/", api.RoomMissions.as_view()),
    path("rooms/<int:room_id>/progress/", api.RoomProgress.as_view()),
    path("missions/<int:mission_id>/attempts/", api.MissionAttempts.as_view()),
    path("missions/<int:mission_id>/close/", api.CloseMission.as_view()),
    path("missions/<int:mission_id>/remove/", api.RemoveMission.as_view()),
    path("missions/<int:mission_id>/sessions/", api.StartCapture.as_view()),
    path("sessions/<uuid:session_id>/", api.UserCapture.as_view()),
    path("sessions/<uuid:session_id>/cancel/", api.CancelCapture.as_view()),
    path("attempts/<int:attempt_id>/review/", api.Review.as_view()),
    path("edge/pending/", api.PendingCaptures.as_view()),
    path("edge/sessions/<uuid:session_id>/", api.EdgeCapture.as_view()),
    path("edge/sessions/<uuid:session_id>/answer/", api.EdgeAnswer.as_view()),
    path("edge/sessions/<uuid:session_id>/result/", api.EdgeResult.as_view()),
    path("edge/sessions/<uuid:session_id>/target/", api.EdgeTarget.as_view(), name="edge-target"),
    path("images/", api.Images.as_view()),
    path("images/<int:attempt_id>/file/", api.ImageFile.as_view(), name="image-file"),
]
