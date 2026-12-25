"""All HTTP routes, one module per area. Handlers stay thin: they call the
controller, a store or app/actions.py and turn the result into an answer
(app/responses.py). On any block the answer is 4xx with a clear reason,
never a silent success."""

from fastapi import APIRouter

from ..agent_download import router as agent_download_router
from ..agent_update import router as agent_update_router
from ..camera_hls import router as camera_hls_router
from ..camera_webrtc import router as camera_webrtc_router
from ..channel_colors import router as channel_colors_router
from ..channel_views import router as channel_views_router
from ..documents import router as documents_router
from ..media import router as media_router
from ..file_actions import router as file_actions_router
from ..mic_sheet import router as mic_sheet_router
from ..performance import router as performance_router
from ..preflight import router as preflight_router
from ..program_pdf import router as program_pdf_router
from ..program_templates import router as program_templates_router
from ..song_remote import router as song_remote_router
from ..songs import router as songs_router
from ..updater import router as updater_router
from . import bible, cameras, controls, desktop, groups, lights, mixer, names, power, program

router = APIRouter()
for _sub in (
    controls.router,
    mixer.router,
    groups.router,
    program.router,
    bible.router,
    desktop.router,
    power.router,
    cameras.router,
    lights.router,
    names.router,
    updater_router,
    agent_download_router,
    agent_update_router,
    channel_colors_router,
    channel_views_router,
    songs_router,
    song_remote_router,
    program_templates_router,
    program_pdf_router,
    mic_sheet_router,
    file_actions_router,
    documents_router,
    media_router,
    preflight_router,
    performance_router,
    camera_hls_router,
    camera_webrtc_router,
):
    router.include_router(_sub)
