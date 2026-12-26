"""Structured, allowlisted runtime events. Never copies log messages/tracebacks."""
import json
import logging
import os
import queue
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
from ..assistant.schemas import LogPageDTO

_LOCK = threading.Lock()
_WRITE_QUEUE: queue.Queue = queue.Queue(maxsize=2048)
_WRITER_THREAD: threading.Thread | None = None
_WRITER_LOCK = threading.Lock()
_FLUSH_EVENT = threading.Event()
LABELS={"runtime_error":"运行错误", "runtime_warning":"运行提醒", "runtime_info":"运行事件", "file_missing":"文件不存在", "permission_denied":"目录或文件权限不足", "storage_unavailable":"存储不可用", "operation_started":"任务开始", "operation_completed":"任务完成", "operation_failed":"任务失败", "operation_recovery":"文件操作需要恢复", "tool_rejected":"工具调用未成功", "scan_started":"目录扫描开始", "scan_completed":"目录扫描结束", "scan_failed":"目录扫描失败", "auto_sync_success":"自动同步成功", "auto_sync_failed":"自动同步失败", "auto_sync_partial":"自动同步部分完成"}
SOURCES={"assistant","scan","download","auto_sync","import","runtime"}

_STATUS_LOCK = threading.Lock()
_counts = {"queue_dropped": 0, "write_failed": 0, "last_write_at": None}
_next_warning = 0.0


def writer_status():
    with _STATUS_LOCK:
        return dict(_counts, queued=_WRITE_QUEUE.qsize())


def _lost(reason, count):
    global _next_warning
    with _STATUS_LOCK:
        _counts[reason] += count
        now = time.monotonic()
        if now < _next_warning:
            return
        _next_warning = now + 60
    # Excluded from SafeEventHandler so a full queue cannot recursively log.
    logging.getLogger(__name__).warning("Runtime event loss: %s", reason)


def log_dir():
    return Path(os.getenv("HE_ASSISTANT_LOG_DIR","/data/assistant-logs" if os.name!="nt" else "data/assistant-logs"))

def event_summary(event):
    value=LABELS.get(event.get('code'),'运行事件')
    done=event.get('progress_count');total=event.get('total_count')
    if type(done) is int and type(total) is int and 0<=done<=10**12 and 0<=total<=10**12:value+=f'；已处理 {done}/{total}'
    return value

def emit_event(service,level,code,object_id=None,summary_fields=None):
    if service not in SOURCES or code not in LABELS:return
    fields=summary_fields or {}
    safe_id=str(object_id) if object_id is not None else None
    if safe_id and not re.fullmatch(r"[A-Za-z0-9_-]{1,150}",safe_id):safe_id=None
    rid=str(fields.get("request_id", ""))
    if not re.fullmatch(r"[0-9a-f-]{36}",rid):rid=None
    event=dict(timestamp=datetime.now(timezone.utc).isoformat(),service=service,level=level if level in ("INFO","WARNING","ERROR") else "INFO",code=code,object_id=safe_id,summary=LABELS[code],request_id=rid,cursor=datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S%f")+"-"+uuid4().hex)
    for key in ('progress_count','total_count'):
        value=fields.get(key)
        if type(value) is int and 0<=value<=10**12:event[key]=value
    if fields.get('status') in ('queued','preparing','running','completed','failed','canceled','interrupted','needs_recovery','success','partial'):event['status']=fields['status']
    event['summary']=event_summary(event)
    _ensure_writer()
    try:
        _WRITE_QUEUE.put_nowait((log_dir(), event))
    except queue.Full:
        _lost("queue_dropped", 1)


def _write_events_batch_sync(root: Path, events: list[dict]) -> None:
    if not events:
        return
    try:
        with _LOCK:
            root.mkdir(parents=True, exist_ok=True, mode=0o700)
            file = root / 'events.jsonl'
            if file.is_symlink():
                raise OSError("Invalid event destination")
            if file.exists() and file.stat().st_size > 5 * 1024 * 1024:
                for i in (2, 1):
                    src = root / ('events.jsonl' if i == 1 else f'events.jsonl.{i-1}')
                    dst = root / f'events.jsonl.{i}'
                    if src.exists():
                        os.replace(src, dst)
            payload = "".join(json.dumps(ev, ensure_ascii=False) + '\n' for ev in events)
            with file.open('a', encoding='utf-8') as out:
                out.write(payload)
            if os.name != "nt":
                file.chmod(0o640)
                if os.geteuid() == 0:
                    os.chown(file, 0, 1000)
            with _STATUS_LOCK:
                _counts["last_write_at"] = datetime.now(timezone.utc).isoformat()
    except OSError:
        _lost("write_failed", len(events))


def _writer_loop() -> None:
    while True:
        first = _WRITE_QUEUE.get()
        batch = [first]
        # Coalesce burst events into a single file open; wake immediately on flush_events().
        if not _FLUSH_EVENT.is_set():
            _FLUSH_EVENT.wait(timeout=0.025)
        while len(batch) < 256:
            try:
                batch.append(_WRITE_QUEUE.get_nowait())
            except queue.Empty:
                break
        try:
            grouped: dict[Path, list[dict]] = {}
            for item in batch:
                if item is not None:
                    root, event = item
                    grouped.setdefault(root, []).append(event)
            for root, events in grouped.items():
                _write_events_batch_sync(root, events)
        finally:
            for _ in batch:
                _WRITE_QUEUE.task_done()
            if _WRITE_QUEUE.unfinished_tasks == 0:
                _FLUSH_EVENT.clear()


def _ensure_writer() -> None:
    global _WRITER_THREAD
    if _WRITER_THREAD is not None and _WRITER_THREAD.is_alive():
        return
    with _WRITER_LOCK:
        if _WRITER_THREAD is None or not _WRITER_THREAD.is_alive():
            _WRITER_THREAD = threading.Thread(
                target=_writer_loop, name="assistant-runtime-logs", daemon=True
            )
            _WRITER_THREAD.start()


def flush_events(timeout: float = 2.0) -> None:
    if _WRITER_THREAD is None or not _WRITER_THREAD.is_alive():
        return
    _FLUSH_EVENT.set()
    deadline = time.monotonic() + timeout
    with _WRITE_QUEUE.all_tasks_done:
        while _WRITE_QUEUE.unfinished_tasks > 0:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            _WRITE_QUEUE.all_tasks_done.wait(timeout=remaining)


class SafeEventHandler(logging.Handler):
    def emit(self, record):
        if not record.name.startswith('app.') or record.name.startswith('app.services.assistant_runtime_logs'):
            return
        service = 'assistant' if '.assistant' in record.name else 'scan' if '.scan' in record.name else 'auto_sync' if 'auto_sync' in record.name else 'download' if 'download' in record.name else 'import' if 'import' in record.name else 'runtime'
        code = 'runtime_error' if record.levelno >= logging.ERROR else 'runtime_warning' if record.levelno >= logging.WARNING else 'runtime_info'
        if record.exc_info and isinstance(record.exc_info, tuple):
            kind = record.exc_info[0]
            if isinstance(kind, type):
                if issubclass(kind, FileNotFoundError):
                    code = 'file_missing'
                elif issubclass(kind, PermissionError):
                    code = 'permission_denied'
        emit_event(service, 'ERROR' if record.levelno >= 40 else 'WARNING' if record.levelno >= 30 else 'INFO', code)


def install_collector():
    root = logging.getLogger()
    if not any(isinstance(x, SafeEventHandler) for x in root.handlers):
        root.addHandler(SafeEventHandler())


def read_events(source, cursor, limit):
    flush_events()
    events = []
    for name in ('events.jsonl','events.jsonl.1','events.jsonl.2'):
        path=log_dir()/name
        if path.is_symlink():continue
        try:
            with path.open(encoding='utf-8') as file:
                for line in file:
                    if len(line)>8192:continue
                    try:
                        item=json.loads(line)
                        if item.get('service') not in SOURCES or item.get('code') not in LABELS:continue
                        if source!='all' and item['service']!=source:continue
                        if cursor and item['cursor']>=cursor:continue
                        item['summary']=event_summary(item)
                        events.append(item)
                    except (ValueError,KeyError,TypeError):continue
        except OSError:pass
    events.sort(key=lambda x:x['cursor'],reverse=True)
    selected=events[:limit]
    return LogPageDTO(items=selected,cursor=cursor,next_cursor=selected[-1]['cursor'] if selected else None,has_more=len(events)>len(selected))
