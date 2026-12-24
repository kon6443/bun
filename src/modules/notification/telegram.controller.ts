import { Controller, Post, Body, HttpCode, HttpStatus, Logger, UseGuards } from '@nestjs/common';
import { ApiTags, ApiOperation, ApiResponse, ApiBody } from '@nestjs/swagger';
import { SkipThrottle } from '@nestjs/throttler';
import { TelegramService, TelegramUpdate } from './telegram.service';
import { TelegramWebhookDto, TelegramWebhookResponseDto } from './notification.dto';
import { NotificationTelegramWebhookUnauthorizedErrorResponseDto } from './notification-error.dto';
import { TelegramWebhookGuard } from './telegram-webhook.guard';
import { ApiCommonInternalServerErrorResponse } from '../../common/decorators/api-error-response.decorator';
import { toErrorDetail } from '../../common/utils/error.utils';

@ApiTags('telegram')
@SkipThrottle() // 텔레그램 Bot API에서 호출 — 스로틀링 제외
@Controller('telegram')
export class TelegramController {
  private readonly logger = new Logger(TelegramController.name);

  constructor(private readonly telegramService: TelegramService) {}

  /**
   * 텔레그램 Webhook 엔드포인트
   * 텔레그램 Bot API에서 설정한 webhook URL로 이벤트가 전송됩니다.
   * 
   * 처리하는 이벤트:
   * - my_chat_member: 봇이 그룹에 추가/제거될 때
   * - message: /start 명령어 처리 (연동 토큰 검증)
   */
  @Post('webhook')
  @UseGuards(TelegramWebhookGuard)
  @HttpCode(HttpStatus.OK)
  @ApiOperation({ summary: '텔레그램 Webhook 수신' })
  @ApiBody({ type: TelegramWebhookDto })
  @ApiResponse({ status: 200, description: '처리 완료', type: TelegramWebhookResponseDto })
  @ApiResponse({
    status: 401,
    description: '텔레그램이 보낸 요청이 아님 (code: NOTIFICATION_TELEGRAM_WEBHOOK_UNAUTHORIZED)',
    type: NotificationTelegramWebhookUnauthorizedErrorResponseDto,
  })
  @ApiCommonInternalServerErrorResponse('서버 오류')
  async handleWebhook(@Body() update: TelegramUpdate): Promise<TelegramWebhookResponseDto> {
    try {
      const result = await this.telegramService.handleWebhook(update);
      return result;
    } catch (error) {
      this.logger.error('Webhook 처리 오류:', toErrorDetail(error));
      // 텔레그램은 200 OK를 받아야 재시도하지 않음
      return { success: false, message: '처리 중 오류 발생' };
    }
  }
}
