import logging
import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections, connection, transaction
from django.utils import timezone

from reviews.labeling import LabelingError, classify_reviews
from reviews.models import ImportBatch, ReviewLabel

logger = logging.getLogger(__name__)


def classify_with_isolation(reviews, failures):
    try:
        return classify_reviews(reviews)
    except LabelingError as exc:
        if len(reviews) == 1:
            failures.append(f"{reviews[0].review_id}: {exc}")
            return []
        midpoint = len(reviews) // 2
        return classify_with_isolation(reviews[:midpoint], failures) + classify_with_isolation(
            reviews[midpoint:], failures
        )


def claim_batch():
    with transaction.atomic():
        batches = ImportBatch.objects.filter(status=ImportBatch.Status.QUEUED).order_by("created_at")
        if connection.features.has_select_for_update_skip_locked:
            batches = batches.select_for_update(skip_locked=True)
        else:
            batches = batches.select_for_update()
        batch = batches.first()
        if batch is None:
            return None
        batch.status = ImportBatch.Status.PROCESSING
        batch.started_at = timezone.now()
        batch.save(update_fields=["status", "started_at"])
        return batch


def process_batch(batch):
    ReviewLabel.objects.filter(review__batch=batch).delete()
    reviews = list(batch.reviews.order_by("review_id"))
    failures = []
    for start in range(0, len(reviews), 20):
        labels = classify_with_isolation(reviews[start : start + 20], failures)
        if labels:
            ReviewLabel.objects.bulk_create(labels, batch_size=500)

    analyzed_count = batch.review_count - len(failures)
    if failures:
        batch.status = (
            ImportBatch.Status.PARTIAL if analyzed_count else ImportBatch.Status.FAILED
        )
        batch.error_message = "\n".join(failures[:5])
        if len(failures) > 5:
            batch.error_message += f"\nAnd {len(failures) - 5} more review(s) failed."
    else:
        batch.status = ImportBatch.Status.COMPLETED
        batch.error_message = ""
    batch.completed_at = timezone.now()
    batch.save(update_fields=["status", "completed_at", "error_message"])


class Command(BaseCommand):
    help = "Process queued review imports using the configured LLM provider."

    def handle(self, *args, **options):
        self.stdout.write("Review analysis worker started.")
        # A container restart can leave batches marked processing or failed.
        # Requeue them and remove partial labels so analysis resumes cleanly.
        stale = ImportBatch.objects.filter(
            status__in=[
                ImportBatch.Status.PROCESSING,
                ImportBatch.Status.FAILED,
            ]
        )
        for batch in stale:
            ReviewLabel.objects.filter(review__batch=batch).delete()
        stale.update(
            status=ImportBatch.Status.QUEUED,
            started_at=None,
            completed_at=None,
            error_message="",
        )
        while True:
            close_old_connections()
            try:
                batch = claim_batch()
                if batch is None:
                    time.sleep(2)
                    continue
                self.stdout.write(f"Processing import batch {batch.id} ({batch.review_count} reviews).")
                try:
                    process_batch(batch)
                except Exception as exc:
                    logger.exception("Review analysis failed for batch %s", batch.id)
                    ReviewLabel.objects.filter(review__batch=batch).delete()
                    batch.status = ImportBatch.Status.FAILED
                    batch.error_message = str(exc)[:2000]
                    batch.completed_at = timezone.now()
                    batch.save(update_fields=["status", "error_message", "completed_at"])
            except Exception:
                logger.exception("Review analysis worker encountered an unexpected error.")
                time.sleep(2)
            finally:
                close_old_connections()
