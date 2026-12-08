from .xiaohongshu import RednoteUploader, XiaohongshuUploader

PLATFORMS = {
    "xiaohongshu": XiaohongshuUploader,
    "xhs": XiaohongshuUploader,
    "rednote": RednoteUploader,
}
