import { useEffect, useMemo, useRef, useState } from 'react';
import { createApiClient } from './api';
import type { Section, User } from './types';
import { ApiContext } from './context';
import { Layout, type PageKey } from './components/Layout';
import { Icon } from './components/Icon';
import { LoginPage } from './pages/LoginPage';
import { RecordsPage } from './pages/RecordsPage';
import { StatePage } from './pages/StatePage';
import { AccessPage } from './pages/AccessPage';

type AppLocation = {
  page: PageKey;
  type?: string;
  record?: string;
  q?: string;
};

function parseLocation(): AppLocation {
  const params = new URLSearchParams(window.location.search);
  const rawPage = params.get('page');
  if (rawPage === 'state' || rawPage === 'access') return { page: rawPage };
  const type = params.get('type') || undefined;
  const record = params.get('record') || undefined;
  const rawQuery = params.get('q');
  const q = rawQuery && rawQuery.trim() ? rawQuery.trim() : undefined;
  return {
    page: 'records',
    ...(type ? { type } : {}),
    ...(q ? { q } : {}),
    ...(record ? { record } : {}),
  };
}

function normalizeLocation(location: AppLocation): AppLocation {
  if (location.page !== 'records') return { page: location.page };
  const next: AppLocation = { page: 'records' };
  if (location.type) next.type = location.type;
  if (location.q && location.q.trim()) next.q = location.q.trim();
  if (location.record) next.record = location.record;
  return next;
}

function buildUrl(location: AppLocation): string {
  const params = new URLSearchParams();
  params.set('page', location.page);
  if (location.page === 'records') {
    if (location.type) params.set('type', location.type);
    if (location.q) params.set('q', location.q);
    if (location.record) params.set('record', location.record);
  }
  return '/?' + params.toString();
}

const DESKTOP_RUNTIME = (() => {
  const local = window.location.hostname === '127.0.0.1'
    && window.location.protocol === 'http:'
    && document.documentElement.hasAttribute('data-desktop');
  const token = local ? document.documentElement.dataset.desktop || '' : '';
  if (local) document.documentElement.removeAttribute('data-desktop');
  return { local, token };
})();

function CenteredMessage({
  icon,
  title,
  text,
  action,
  spinner,
}: {
  icon: string;
  title: string;
  text: string;
  action?: React.ReactNode;
  spinner?: boolean;
}) {
  return (
    <div className="flex min-h-screen items-center justify-center bg-gradient-to-br from-brand-50 via-slate-50 to-sky-50 px-4 py-10">
      <div className="card w-full max-w-md p-7 text-center">
        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-brand-600 text-white">
          <Icon name={spinner ? 'spinner' : icon} className="h-6 w-6" />
        </div>
        <h1 className="mt-4 text-xl font-bold tracking-tight text-slate-900">{title}</h1>
        <p className="mt-2 text-sm leading-6 text-slate-500">{text}</p>
        {action ? <div className="mt-5">{action}</div> : null}
      </div>
    </div>
  );
}

export function App() {
  const desktop = DESKTOP_RUNTIME;
  const [token, setToken] = useState(() => (
    desktop.local ? '' : window.sessionStorage.getItem('ws.key') || ''
  ));
  const [user, setUser] = useState<User | null>(null);
  const [authState, setAuthState] = useState<'loading' | 'login' | 'ready' | 'error'>('loading');
  const [authError, setAuthError] = useState('');
  const [loginBusy, setLoginBusy] = useState(false);
  const [localEnded, setLocalEnded] = useState(false);
  const [sections, setSections] = useState<Section[]>([]);
  const [loc, setLoc] = useState<AppLocation>(() => parseLocation());
  const locRef = useRef(loc);
  locRef.current = loc;
  const verified = useRef<string | null>(null);

  const api = useMemo(
    () => createApiClient({ token, desktopToken: desktop.token, local: desktop.local }),
    [token, desktop.local, desktop.token],
  );

  useEffect(() => {
    const onPop = () => setLoc(parseLocation());
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
  }, []);

  function navigate(patch: Partial<AppLocation>, opts?: { replace?: boolean }) {
    const next = normalizeLocation({ ...locRef.current, ...patch });
    const url = buildUrl(next);
    locRef.current = next;
    if (opts?.replace) {
      window.history.replaceState(window.history.state, '', url);
    } else {
      window.history.pushState({ inApp: true }, '', url);
      window.scrollTo(0, 0);
    }
    setLoc(next);
  }

  useEffect(() => {
    if (localEnded) return;
    if (!desktop.local && !token) {
      setAuthState('login');
      return;
    }
    const key = desktop.local ? desktop.token : token;
    if (verified.current === key) return;
    const controller = new AbortController();
    setAuthState('loading');
    api.get<User>('/v3/me', { signal: controller.signal })
      .then((nextUser) => {
        if (controller.signal.aborted) return;
        verified.current = key;
        setUser(nextUser);
        setAuthState('ready');
        setLoginBusy(false);
      })
      .catch((err) => {
        if (controller.signal.aborted || err?.name === 'AbortError') return;
        verified.current = null;
        setUser(null);
        setLoginBusy(false);
        if (err?.status === 401) {
          if (!desktop.local) {
            window.sessionStorage.removeItem('ws.key');
            setToken('');
            setAuthError(token ? 'Неверный ключ доступа. Проверьте ключ и попробуйте снова.' : '');
            setAuthState('login');
          } else {
            setAuthError('Локальный ключ не принят сервером. Запустите ярлык WorldStore заново.');
            setAuthState('error');
          }
        } else {
          setAuthError(
            desktop.local
              ? 'Не удалось подключиться через локальный клиент. Запустите ярлык WorldStore заново.'
              : err?.message || 'Нет связи с сервером. Проверьте подключение.',
          );
          setAuthState('error');
        }
      });
    return () => controller.abort();
  }, [api, token, desktop.local, localEnded]);

  useEffect(() => {
    if (authState !== 'ready' || !user) return;
    const controller = new AbortController();
    api.get<{ sections: Section[] }>('/v3/ui/catalog', { signal: controller.signal })
      .then((response) => {
        if (!controller.signal.aborted) setSections(response.sections);
      })
      .catch(() => {});
    return () => controller.abort();
  }, [api, authState, user]);

  useEffect(() => {
    if (authState === 'ready' && user && !user.owner && (loc.page === 'state' || loc.page === 'access')) {
      navigate({ page: 'records', type: undefined, record: undefined, q: undefined }, { replace: true });
    }
  }, [authState, user, loc.page]);

  useEffect(() => {
    if (authState !== 'ready' || !user) return;
    if (loc.page === 'records' && !loc.record) document.title = 'Записи · WorldStore';
    else if (loc.page === 'state') document.title = 'Состояние · WorldStore';
    else if (loc.page === 'access') document.title = 'Доступы · WorldStore';
  }, [authState, user, loc.page, loc.record]);

  async function submitLogin(key: string) {
    if (loginBusy) return;
    setAuthError('');
    setLoginBusy(true);
    try {
      const probe = createApiClient({ token: key, desktopToken: '', local: false });
      const nextUser = await probe.get<User>('/v3/me');
      window.sessionStorage.setItem('ws.key', key);
      verified.current = key;
      setUser(nextUser);
      setToken(key);
      setAuthState('ready');
      setLoginBusy(false);
    } catch (err) {
      setLoginBusy(false);
      const status = err && typeof err === 'object' && 'status' in err ? (err as { status: number }).status : 0;
      setAuthError(
        status === 401
          ? 'Неверный ключ доступа. Проверьте ключ и попробуйте снова.'
          : (err as Error)?.message || 'Нет связи с сервером. Проверьте подключение.',
      );
    }
  }

  async function logout() {
    if (desktop.local) {
      try {
        await api.post('/local/logout');
      } catch {
        // The local proxy may already be closed.
      }
      setUser(null);
      setAuthState('login');
      setLocalEnded(true);
      return;
    }
    verified.current = null;
    (window as unknown as { lockSecrets?: () => void }).lockSecrets?.();
    window.sessionStorage.removeItem('ws.key');
    setToken('');
    setUser(null);
    setAuthError('');
    setAuthState('login');
    navigate({ page: 'records', type: undefined, record: undefined, q: undefined }, { replace: true });
  }

  if (localEnded) {
    return (
      <CenteredMessage
        icon="logout"
        title="Локальный клиент завершён"
        text="Чтобы снова открыть хранилище, запустите ярлык WorldStore на рабочем столе. Ключ доступа остаётся на устройстве."
      />
    );
  }

  if (authState === 'loading' || (authState === 'ready' && !user)) {
    return <CenteredMessage icon="logo" spinner title="WorldStore" text="Проверяем доступ…" />;
  }

  if (authState === 'error') {
    return (
      <CenteredMessage
        icon="alert"
        title="Нет подключения"
        text={authError || 'Локальный клиент WorldStore недоступен. Запустите ярлык заново.'}
        action={
          <button type="button" className="btn-primary" onClick={() => window.location.reload()}>
            <Icon name="refresh" className="h-4 w-4" />
            Повторить
          </button>
        }
      />
    );
  }

  if (authState === 'login' || !user) {
    return <LoginPage error={authError} busy={loginBusy} onSubmit={submitLogin} />;
  }

  if (!user.owner && (loc.page === 'state' || loc.page === 'access')) {
    return <CenteredMessage icon="shield" spinner title="Перенаправляем" text="Раздел доступен только владельцу." />;
  }

  const content = loc.page === 'state' ? (
    <StatePage navigate={(patch) => navigate(patch)} />
  ) : loc.page === 'access' ? (
    <AccessPage />
  ) : (
    <RecordsPage
      loc={{ page: 'records', type: loc.type, record: loc.record, q: loc.q }}
      sections={sections}
      onSections={setSections}
      navigate={navigate}
    />
  );

  return (
    <ApiContext.Provider value={api}>
      <Layout
        user={user}
        page={loc.page}
        activeType={loc.page === 'records' ? loc.type : undefined}
        sections={sections}
        onNavigate={(patch) => navigate(patch)}
        onLogout={logout}
      >
        {content}
      </Layout>
    </ApiContext.Provider>
  );
}
