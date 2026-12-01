from django.db import models


class ImportBatch(models.Model):
    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        PROCESSING = "processing", "Processing"
        COMPLETED = "completed", "Completed"
        PARTIAL = "partial", "Partially completed"
        FAILED = "failed", "Failed"

    status = models.CharField(max_length=16, choices=Status.choices, default=Status.QUEUED)
    review_count = models.PositiveIntegerField(default=0)
    error_message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]


class Review(models.Model):
    batch = models.ForeignKey(ImportBatch, on_delete=models.CASCADE, related_name="reviews")
    review_id = models.CharField(max_length=100, unique=True)
    date = models.DateField()
    city = models.CharField(max_length=100)
    platform = models.CharField(max_length=50)
    rating = models.PositiveSmallIntegerField()
    review_text = models.TextField(blank=True)

    class Meta:
        ordering = ["-date", "review_id"]
        indexes = [
            models.Index(fields=["city", "date"]),
            models.Index(fields=["platform", "date"]),
        ]


class ReviewLabel(models.Model):
    class Sentiment(models.TextChoices):
        POSITIVE = "positive", "Positive"
        NEGATIVE = "negative", "Negative"
        NEUTRAL = "neutral", "Neutral"

    review = models.ForeignKey(Review, on_delete=models.CASCADE, related_name="labels")
    theme = models.CharField(max_length=120)
    sub_theme = models.CharField(max_length=120)
    sentiment = models.CharField(max_length=8, choices=Sentiment.choices)

    class Meta:
        ordering = ["theme", "sub_theme"]
        constraints = [
            models.UniqueConstraint(fields=["review", "theme"], name="one_theme_per_review"),
        ]
        indexes = [models.Index(fields=["theme", "sub_theme"])]
