"""WaveSpeed AI image editing nodes for ComfyUI."""

from comfy_api.latest import ComfyExtension, io

from .wavespeed_api import config
from .wavespeed_api.nodes import WaveSpeedEditImage, WaveSpeedMaskedEdit

WEB_DIRECTORY = "./web"


class WaveSpeedImageEditExtension(ComfyExtension):
    async def on_load(self) -> None:
        from server import PromptServer

        config.register(PromptServer.instance.routes)

    async def get_node_list(self) -> list[type[io.ComfyNode]]:
        return [WaveSpeedEditImage, WaveSpeedMaskedEdit]


async def comfy_entrypoint() -> WaveSpeedImageEditExtension:
    return WaveSpeedImageEditExtension()
