import { useEffect, useState } from 'react';
import type { ApiClient } from '../api';
import type { Attachment } from '../types';
import { fileExtension, formatBytes, isImageFile, isTextFile } from '../lib/format';
import { Icon } from './Icon';
import { Modal } from './Modal';

type Preview = {
  kind: 'image' | 'text';
  title: string;
  url?: string;
  text?: string;
};

export function AttachmentActions({
  api,
  attachment,
  at,
}: {
  api: ApiClient;
  attachment: Attachment;
  at: number;
}) {
  const [busy, setBusy] = useState<'open' | 'download' | null>(null);
  const [error, setError] = useState('');
  const [preview, setPreview] = useState<Preview | null>(null);

  useEffect(() => () => {
    if (preview?.url) URL.revokeObjectURL(preview.url);
  }, [preview]);

  async function fetchBlob(): Promise<Blob> {
    const query = Number.isFinite(at) ? `?at=${at}` : '';
    return api.get<Blob>(`/v3/files/${encodeURIComponent(attachment.id)}${query}`, { binary: true });
  }

  function failureMessage(err: unknown): string {
    if (err && typeof err === 'object' && 'status' in err) {
      const status = (err as { status: number }).status;
      if (status === 404) return 'Файл не найден или недоступен.';
      if (status === 403) return 'Нет доступа к этому файлу.';
    }
    return 'Не удалось получить файл. Попробуйте ещё раз.';
  }

  async function download() {
    setError('');
    setBusy('download');
    try {
      const blob = await fetchBlob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = attachment.title || 'file';
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 60000);
    } catch (err) {
      setError(failureMessage(err));
    } finally {
      setBusy(null);
    }
  }

  async function open() {
    setError('');
    setBusy('open');
    const extension = fileExtension(attachment.title);
    const knownImage = ['png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp'].includes(extension);
    const knownText = ['csv', 'txt', 'json', 'md', 'tsv'].includes(extension);
    let win: Window | null = null;
    if (!knownImage && !knownText) {
      win = window.open('', '_blank');
      if (win) win.opener = null;
    }
    try {
      const blob = await fetchBlob();
      const type = blob.type || '';
      if (isImageFile(attachment.title, type) || (knownImage && type === '')) {
        const url = URL.createObjectURL(blob);
        setPreview({ kind: 'image', title: attachment.title, url });
      } else if (isTextFile(attachment.title, type) || (knownText && type === '')) {
        const raw = await blob.text();
        const text = raw.length > 300000 ? raw.slice(0, 300000) + '\n\n… Показаны первые 300 000 символов.' : raw;
        setPreview({ kind: 'text', title: attachment.title, text });
      } else {
        const url = URL.createObjectURL(blob);
        if (win) {
          win.location.href = url;
          window.setTimeout(() => URL.revokeObjectURL(url), 60000);
        } else {
          setError('Браузер заблокировал новое окно. Скачайте файл кнопкой «Скачать».');
          URL.revokeObjectURL(url);
        }
      }
    } catch (err) {
      if (win) win.close();
      setError(failureMessage(err));
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="flex flex-col gap-1.5 sm:items-end">
      <div className="flex flex-wrap gap-2">
        <button type="button" className="btn-secondary btn-sm" onClick={open} disabled={busy != null}>
          {busy === 'open' ? <Icon name="spinner" className="h-3.5 w-3.5" /> : <Icon name="open" className="h-3.5 w-3.5" />}
          Открыть
        </button>
        <button type="button" className="btn-primary btn-sm" onClick={download} disabled={busy != null}>
          {busy === 'download' ? <Icon name="spinner" className="h-3.5 w-3.5" /> : <Icon name="download" className="h-3.5 w-3.5" />}
          Скачать
        </button>
      </div>
      {error ? <p role="alert" className="max-w-xs text-xs text-red-600">{error}</p> : null}
      <Modal
        open={preview != null}
        onClose={() => setPreview(null)}
        title={preview?.title || 'Просмотр файла'}
        wide
      >
        {preview?.kind === 'image' && preview.url ? (
          <img
            src={preview.url}
            alt={preview.title}
            className="mx-auto max-h-[68vh] max-w-full rounded-lg object-contain"
          />
        ) : null}
        {preview?.kind === 'text' ? (
          <pre className="max-h-[68vh] overflow-auto whitespace-pre-wrap break-words rounded-xl border border-slate-200 bg-slate-50 p-4 font-mono text-xs leading-5 text-slate-700">
            {preview.text}
          </pre>
        ) : null}
        {preview ? (
          <div className="mt-4 flex justify-end">
            <button type="button" className="btn-secondary" onClick={() => setPreview(null)}>
              Закрыть
            </button>
          </div>
        ) : null}
      </Modal>
    </div>
  );
}

export function AttachmentRow({
  api,
  attachment,
  at,
}: {
  api: ApiClient;
  attachment: Attachment;
  at: number;
}) {
  const extension = fileExtension(attachment.title);
  const isImage = ['png', 'jpg', 'jpeg', 'gif', 'webp'].includes(extension);
  return (
    <div className="flex flex-col gap-3 rounded-xl border border-slate-200 bg-slate-50/50 p-3.5 sm:flex-row sm:items-center sm:justify-between">
      <div className="flex min-w-0 items-center gap-3">
        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-white text-brand-700 ring-1 ring-slate-200">
          <Icon name={isImage ? 'image' : 'file'} className="h-5 w-5" />
        </div>
        <div className="min-w-0">
          <p className="break-words text-sm font-medium text-slate-800">{attachment.title}</p>
          <p className="mt-0.5 text-xs text-slate-500">{formatBytes(attachment.bytes)}</p>
        </div>
      </div>
      <AttachmentActions api={api} attachment={attachment} at={at} />
    </div>
  );
}
