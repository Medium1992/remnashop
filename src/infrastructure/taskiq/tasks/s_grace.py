from dishka.integrations.taskiq import FromDishka, inject

from src.infrastructure.services.s.grace import GracePeriod
from src.infrastructure.taskiq.broker import broker


# Every 10 minutes: graces whose end the panel's webhook did not report.
@broker.task(schedule=[{"cron": "*/10 * * * *"}], retry_on_error=False)
@inject(patch_module=True)
async def s_grace_task(grace: FromDishka[GracePeriod]) -> None:
    await grace.run()
