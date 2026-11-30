"""
图片上传模块
负责上传本地和远程图片到飞书
"""

import os
import tempfile

import lark_oapi as lark
import requests
from lark_oapi.api.drive.v1 import *


def upload_image(image_path: str, client: lark.Client) -> str:
    """
    上传图片到飞书，返回 file_token

    Args:
        image_path: 图片文件路径
        client: 飞书客户端

    Returns:
        file_token: 飞书文件令牌

    Raises:
        FileNotFoundError: 文件不存在
        Exception: 上传失败
    """
    if not os.path.exists(image_path):
        raise FileNotFoundError(f"图片文件不存在: {image_path}")

    with open(image_path, "rb") as f:
        request = (
            UploadAllMediaRequest.builder()
            .request_body(
                UploadAllMediaRequestBody.builder()
                .file_name(os.path.basename(image_path))
                .parent_type("explorer")
                .parent_node("")
                .size(os.path.getsize(image_path))
                .file(f)
                .build()
            )
            .build()
        )

        response = client.drive.v1.media.upload_all(request)
        if response.success():
            return response.data.file_token
        else:
            raise Exception(f"图片上传失败: {response.msg}")


def download_remote_image(url: str) -> str:
    """
    下载远程图片到临时文件

    Args:
        url: 图片 URL

    Returns:
        临时文件路径

    Raises:
        requests.RequestException: 下载失败
    """
    response = requests.get(url, timeout=10)
    response.raise_for_status()

    # 保存到临时文件
    suffix = os.path.splitext(url)[1] or ".jpg"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(response.content)
        return tmp.name


def upload_image_from_url(url: str, client: lark.Client) -> str:
    """
    从 URL 下载并上传图片到飞书

    Args:
        url: 图片 URL
        client: 飞书客户端

    Returns:
        file_token: 飞书文件令牌

    Raises:
        Exception: 下载或上传失败
    """
    tmp_path = None
    try:
        tmp_path = download_remote_image(url)
        file_token = upload_image(tmp_path, client)
        return file_token
    finally:
        # 清理临时文件
        if tmp_path and os.path.exists(tmp_path):
            os.unlink(tmp_path)
