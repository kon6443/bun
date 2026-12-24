import { ExecutionContext, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { TELEGRAM_WEBHOOK_SECRET_HEADER, TelegramWebhookGuard } from './telegram-webhook.guard';

const SECRET = 'test-webhook-secret';

const buildGuard = (secret: string | undefined) =>
  new TelegramWebhookGuard({ get: () => secret } as unknown as ConfigService);

const contextWith = (headerValue: string | undefined) =>
  ({
    switchToHttp: () => ({
      getRequest: () => ({
        header: (name: string) =>
          name === TELEGRAM_WEBHOOK_SECRET_HEADER ? headerValue : undefined,
      }),
    }),
  }) as unknown as ExecutionContext;

describe('TelegramWebhookGuard', () => {
  let warn: jest.SpyInstance;

  beforeEach(() => {
    warn = jest.spyOn(Logger.prototype, 'warn').mockImplementation();
  });

  afterEach(() => {
    jest.restoreAllMocks();
  });

  it('시크릿이 일치하면 통과하고 경고를 남기지 않아야 함', () => {
    expect(buildGuard(SECRET).canActivate(contextWith(SECRET))).toBe(true);
    expect(warn).not.toHaveBeenCalled();
  });

  it.each([
    ['헤더 없음', undefined],
    ['빈 값', ''],
    ['길이가 다른 값', 'wrong'],
    ['길이가 같은 다른 값', 'test-webhook-secreT'],
  ])('%s이면 401 NOTIFICATION_TELEGRAM_WEBHOOK_UNAUTHORIZED여야 함', (_name, header) => {
    expect(() => buildGuard(SECRET).canActivate(contextWith(header))).toThrow(
      expect.objectContaining({
        status: 401,
        code: 'NOTIFICATION_TELEGRAM_WEBHOOK_UNAUTHORIZED',
      }),
    );
  });

  it.each([
    ['미설정', undefined],
    ['빈 문자열', ''],
  ])('환경변수가 %s이면 경고를 남기고 통과해야 함 — 등록 전 배포에서 연동이 끊기지 않게', (_name, secret) => {
    expect(buildGuard(secret).canActivate(contextWith(undefined))).toBe(true);
    expect(warn).toHaveBeenCalledTimes(1);
  });
});
