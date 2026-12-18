import { useState, type FormEvent } from 'react';
import { Icon } from '../components/Icon';

type LoginPageProps = {
  error: string;
  busy: boolean;
  onSubmit: (key: string) => void;
};

export function LoginPage({ error, busy, onSubmit }: LoginPageProps) {
  const [value, setValue] = useState('');
  const [visible, setVisible] = useState(false);

  function submit(event: FormEvent) {
    event.preventDefault();
    const token = value.trim();
    if (!token || busy) return;
    onSubmit(token);
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-gradient-to-br from-brand-50 via-slate-50 to-sky-50 px-4 py-10">
      <div className="w-full max-w-md">
        <div className="mb-6 flex flex-col items-center text-center">
          <div className="flex h-14 w-14 items-center justify-center rounded-2xl bg-brand-600 text-white shadow-lg shadow-brand-600/20">
            <Icon name="logo" className="h-8 w-8" />
          </div>
          <h1 className="mt-4 text-2xl font-bold tracking-tight text-slate-900">WorldStore</h1>
          <p className="mt-1 text-sm text-slate-500">Личное хранилище документов и сведений</p>
        </div>
        <form onSubmit={submit} className="card p-6 sm:p-8">
          <div className="mb-5">
            <h2 className="text-lg font-semibold text-slate-900">Вход в хранилище</h2>
            <p className="mt-1 text-sm leading-6 text-slate-500">
              Введите ключ доступа. Он используется только в этой вкладке и очищается при выходе.
            </p>
          </div>
          <label className="block">
            <span className="mb-1.5 block text-sm font-medium text-slate-700">Ключ доступа</span>
            <div className="relative">
              <span className="pointer-events-none absolute inset-y-0 left-0 flex items-center pl-3 text-slate-500">
                <Icon name="lock" className="h-4 w-4" />
              </span>
              <input
                type={visible ? 'text' : 'password'}
                className="input pl-9 pr-11"
                value={value}
                onChange={(event) => setValue(event.target.value)}
                autoComplete="off"
                autoFocus
                required
                placeholder="Вставьте ключ"
                aria-label="Ключ доступа"
              />
              <button
                type="button"
                className="absolute inset-y-0 right-0 flex items-center px-3 text-slate-500 hover:text-slate-600"
                onClick={() => setVisible((current) => !current)}
                aria-label={visible ? 'Скрыть ключ' : 'Показать ключ'}
              >
                <Icon name={visible ? 'eyeOff' : 'eye'} className="h-4 w-4" />
              </button>
            </div>
          </label>
          {error ? (
            <p role="alert" className="mt-4 rounded-xl border border-red-200 bg-red-50 px-3 py-2.5 text-sm text-red-700">
              {error}
            </p>
          ) : null}
          <button type="submit" className="btn-primary mt-5 w-full py-3" disabled={busy || !value.trim()}>
            {busy ? <Icon name="spinner" className="h-4 w-4" /> : <Icon name="key" className="h-4 w-4" />}
            {busy ? 'Проверяем ключ…' : 'Войти'}
          </button>
        </form>
        <p className="mt-5 text-center text-xs leading-5 text-slate-500">
          Доступ защищён HTTPS. Ключ не передаётся в адресе страницы.
        </p>
      </div>
    </div>
  );
}
