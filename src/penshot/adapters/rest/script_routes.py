"""剧本导入路由：上传剧本文件与按目录批量加载。"""

from fastapi import File, HTTPException, UploadFile, status

from penshot.adapters.rest.dependencies import create_router
from penshot.adapters.rest.schemas import (
    ScriptDirectoryLoadRequest,
    ScriptDirectoryLoadResponse,
    ScriptDocumentResponse,
    SkippedScriptFileResponse,
)
from penshot.adapters.rest.script_loader import (
    MAX_SCRIPT_FILE_BYTES,
    ScriptDirectoryNotFoundError,
    ScriptImportError,
    load_script_file_bytes,
    load_scripts_from_directory,
)
from penshot.logger import error, info

router = create_router()


def _to_document_response(imported) -> ScriptDocumentResponse:
    return ScriptDocumentResponse(
        filename=imported.filename,
        format=imported.format,
        content=imported.content,
        char_count=imported.char_count,
        size_bytes=imported.size_bytes,
    )


@router.post("/scripts/upload", response_model=ScriptDocumentResponse)
async def upload_script_file(
    file: UploadFile = File(
        ...,
        description="剧本文件（支持 txt、md、pdf、docx）",
    ),
) -> ScriptDocumentResponse:
    """上传剧本文件并提取纯文本内容。

    支持 txt、md、pdf、docx；旧版 .doc 二进制格式需先转换为 .docx 或 PDF。
    """
    try:
        data = await file.read(MAX_SCRIPT_FILE_BYTES + 1)
        imported = load_script_file_bytes(file.filename or "", data)
        info(f"剧本文件上传解析成功: {imported.filename} ({imported.char_count}字符)")
        return _to_document_response(imported)
    except ScriptImportError as exc:
        error(f"剧本文件解析失败: {exc}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    finally:
        await file.close()


@router.post("/scripts/load-directory", response_model=ScriptDirectoryLoadResponse)
def load_script_directory(
    request: ScriptDirectoryLoadRequest,
) -> ScriptDirectoryLoadResponse:
    """扫描本机目录并自动加载其中的剧本文档。

    仅解析支持格式的文件；隐藏文件、符号链接和非剧本文件会被跳过或忽略。
    该接口会读取服务端本机目录，仅应部署在可信内网或本机环境中。
    """
    try:
        result = load_scripts_from_directory(
            request.directory,
            recursive=request.recursive,
            max_files=request.max_files,
        )
    except ScriptDirectoryNotFoundError as exc:
        error(f"剧本目录不存在: {exc}")
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except ScriptImportError as exc:
        error(f"剧本目录加载失败: {exc}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc

    info(f"剧本目录加载完成: {result.directory}，成功 {len(result.scripts)} 个")
    return ScriptDirectoryLoadResponse(
        directory=result.directory,
        recursive=result.recursive,
        loaded_count=len(result.scripts),
        skipped_count=len(result.skipped),
        ignored_count=result.ignored_count,
        truncated=result.truncated,
        scripts=[_to_document_response(item) for item in result.scripts],
        skipped=[
            SkippedScriptFileResponse(filename=item.filename, reason=item.reason)
            for item in result.skipped
        ],
    )
