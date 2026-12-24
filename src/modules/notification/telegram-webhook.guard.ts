import { CanActivate, ExecutionContext, Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { createHash, timingSafeEqual } from 'crypto';
import { Request } from 'express';
import { NotificationTelegramWebhookUnauthorizedErrorResponseDto } from './notification-error.dto';

/** setWebhook의 secret_token으로 등록한 값을 텔레그램이 매 요청에 실어 보내는 헤더 */
export const TELEGRAM_WEBHOOK_SECRET_HEADER = 'x-telegram-bot-api-secret-token';

const sha256 = (value: string): Buffer => createHash('sha256').update(value).digest();

/**
 * webhook 요청이 텔레그램에서 왔는지 확인한다.
 *
 * `BOT_WEBHOOK_SECRET_TELEGRAM`이 없으면 경고만 남기고 통과시킨다 — 시크릿을 등록하기 전에
 * 배포돼도 팀 연동이 끊기지 않게 하기 위함이다. 등록 절차는 docs/deploy.md.
 */
@Injectable()
export class TelegramWebhookGuard implements CanActivate {
  private readonly logger = new Logger(TelegramWebhookGuard.name);
  private readonly expected: Buffer | null;

  constructor(configService: ConfigService) {
    const secret = configService.get<string>('BOT_WEBHOOK_SECRET_TELEGRAM');
    this.expected = secret ? sha256(secret) : null;
    if (!this.expected) {
      this.logger.warn(
        'BOT_WEBHOOK_SECRET_TELEGRAM 환경변수가 없어 텔레그램 webhook 발신자를 검증하지 않습니다.',
      );
    }
  }

  canActivate(context: ExecutionContext): boolean {
    if (!this.expected) return true;

    const received = context
      .switchToHttp()
      .getRequest<Request>()
      .header(TELEGRAM_WEBHOOK_SECRET_HEADER);

    // 길이가 달라도 비교할 수 있게 해시끼리 비교한다
    if (!received || !timingSafeEqual(sha256(received), this.expected)) {
      throw new NotificationTelegramWebhookUnauthorizedErrorResponseDto();
    }
    return true;
  }
}
