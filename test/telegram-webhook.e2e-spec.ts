import request from 'supertest';
import { ConfigService } from '@nestjs/config';
import { TelegramController } from '../src/modules/notification/telegram.controller';
import { TelegramService } from '../src/modules/notification/telegram.service';
import { createE2eApp, E2eApp } from './helpers/e2e-app';

const SECRET = 'e2e-webhook-secret';
const HEADER = 'X-Telegram-Bot-Api-Secret-Token';
/** 봇이 그룹에서 제거됐다는 이벤트 — 위조되면 팀 연동이 끊긴다 */
const KICKED = {
  update_id: 1,
  my_chat_member: {
    chat: { id: -100, type: 'group' },
    from: { id: 1, first_name: 'x' },
    date: 0,
    old_chat_member: { user: { id: 2 }, status: 'member' },
    new_chat_member: { user: { id: 2 }, status: 'kicked' },
  },
};

describe('E2E 텔레그램 webhook 발신자 검증', () => {
  let e2e: E2eApp;
  const handleWebhook = jest.fn();

  beforeEach(async () => {
    handleWebhook.mockReset().mockResolvedValue({ success: true, message: 'ok' });
    e2e = await createE2eApp({
      controllers: [TelegramController],
      providers: [
        { provide: TelegramService, useValue: { handleWebhook } },
        {
          provide: ConfigService,
          useValue: { get: (key: string) => (key === 'BOT_WEBHOOK_SECRET_TELEGRAM' ? SECRET : undefined) },
        },
      ],
    });
  });

  afterEach(async () => {
    await e2e.app.close();
  });

  const post = () => request(e2e.app.getHttpServer()).post(e2e.url('/telegram/webhook'));

  it('시크릿이 맞으면 200으로 처리해야 함', async () => {
    await post().set(HEADER, SECRET).send(KICKED).expect(200);
    expect(handleWebhook).toHaveBeenCalledWith(KICKED);
  });

  it.each([
    ['없으면', undefined],
    ['틀리면', 'forged'],
  ])('시크릿이 %s 401이고 서비스를 호출하지 않아야 함', async (_name, secret) => {
    const req = post();
    if (secret) req.set(HEADER, secret);
    const res = await req.send(KICKED).expect(401);

    expect(res.body.code).toBe('NOTIFICATION_TELEGRAM_WEBHOOK_UNAUTHORIZED');
    expect(handleWebhook).not.toHaveBeenCalled();
  });
});
