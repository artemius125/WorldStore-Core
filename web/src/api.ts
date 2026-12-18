export type ApiRuntime = {
  token: string;
  desktopToken: string;
  local: boolean;
};

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

type RequestOptions = {
  method?: string;
  body?: string;
  signal?: AbortSignal;
  binary?: boolean;
};

const STATUS_MESSAGES: Record<number, string> = {
  400: 'Некорректный запрос.',
  401: 'Проверьте ключ доступа.',
  403: 'Недостаточно прав для этого раздела.',
  404: 'Запись не найдена или недоступна.',
  409: 'Данные изменились. Обновите страницу и повторите действие.',
  413: 'Файл слишком большой.',
  422: 'Проверьте параметры запроса.',
};

export function createApiClient(runtime: ApiRuntime) {
  async function request<T = unknown>(path: string, opts: RequestOptions = {}): Promise<T> {
    if (!/^\/v3\//.test(path) && path !== '/local/logout') {
      throw new ApiError(400, 'Недоступный путь запроса.');
    }
    const headers = new Headers({ 'X-WorldStore': runtime.local ? runtime.desktopToken : 'ui' });
    if (!runtime.local && runtime.token) headers.set('Authorization', 'Bearer ' + runtime.token);
    if (opts.body) headers.set('Content-Type', 'application/json');
    let response: Response;
    try {
      response = await fetch(path, {
        method: opts.method || 'GET',
        body: opts.body,
        headers,
        signal: opts.signal,
        redirect: 'error',
        cache: 'no-store',
        credentials: 'same-origin',
      });
    } catch (error) {
      if ((error as Error)?.name === 'AbortError') throw error;
      throw new ApiError(0, 'Нет связи с сервером. Проверьте подключение к WorldStore.');
    }
    if (!response.ok) {
      const message = response.status >= 500
        ? 'На сервере произошла ошибка. Попробуйте ещё раз.'
        : STATUS_MESSAGES[response.status] || 'Не удалось выполнить запрос.';
      throw new ApiError(response.status, message);
    }
    if (response.status === 204) return null as T;
    if (opts.binary) return (await response.blob()) as T;
    try {
      return (await response.json()) as T;
    } catch {
      throw new ApiError(response.status, 'Сервер вернул неожиданный ответ.');
    }
  }

  return {
    runtime,
    request,
    get<T = unknown>(path: string, opts: Omit<RequestOptions, 'method' | 'body'> = {}) {
      return request<T>(path, { ...opts, method: 'GET' });
    },
    post<T = unknown>(path: string, body?: unknown, opts: Omit<RequestOptions, 'method' | 'body'> = {}) {
      return request<T>(path, {
        ...opts,
        method: 'POST',
        body: body === undefined ? undefined : JSON.stringify(body),
      });
    },
    del<T = unknown>(path: string, opts: Omit<RequestOptions, 'method' | 'body'> = {}) {
      return request<T>(path, { ...opts, method: 'DELETE' });
    },
  };
}

export type ApiClient = ReturnType<typeof createApiClient>;
