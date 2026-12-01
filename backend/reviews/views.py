import csv
import io
from datetime import datetime

from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.db.models import Count, Q
from django.db.models.functions import TruncMonth
from django.http import HttpResponse
from rest_framework import status
from rest_framework.decorators import api_view, parser_classes
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response

from .models import ImportBatch, Review, ReviewLabel

LABEL_AVAILABLE_STATUSES = (
    ImportBatch.Status.PROCESSING,
    ImportBatch.Status.COMPLETED,
    ImportBatch.Status.PARTIAL,
)


@api_view(["GET"])
def health(request):
    connection.ensure_connection()
    return Response(
        {
            "status": "ok",
            "llm_configured": settings.LLM_CONFIGURED,
            "llm_provider": settings.LLM_PROVIDER,
        }
    )


@api_view(["GET"])
def processing_status(request):
    batch = ImportBatch.objects.first()
    message = ""
    if not settings.LLM_CONFIGURED:
        message = settings.LLM_CONFIGURATION_ERROR
    elif batch and batch.status == ImportBatch.Status.FAILED:
        message = batch.error_message
    elif batch and batch.status == ImportBatch.Status.QUEUED:
        message = "Reviews are being analyzed. This page will refresh automatically."
    analyzed_count = (
        ReviewLabel.objects.filter(review__batch=batch).values("review_id").distinct().count()
        if batch and batch.status in LABEL_AVAILABLE_STATUSES
        else 0
    )
    if batch and batch.status == ImportBatch.Status.PROCESSING:
        message = (
            f"Analysis has completed for {analyzed_count} of {batch.review_count} reviews so far. "
            "Results appear below as each batch finishes."
        )
    if batch and batch.status == ImportBatch.Status.PARTIAL:
        failed_count = batch.review_count - analyzed_count
        message = (
            f"Analysis completed for {analyzed_count} of {batch.review_count} reviews. "
            f"{failed_count} review(s) could not be analyzed. "
            "Labels for successful reviews are shown below. "
            f"{batch.error_message}"
        )
    return Response(
        {
            "llm_configured": settings.LLM_CONFIGURED,
            "llm_provider": settings.LLM_PROVIDER,
            "status": batch.status if batch else "empty",
            "review_count": batch.review_count if batch else 0,
            "analyzed_count": analyzed_count,
            "message": message,
        }
    )


def _parse_csv(upload):
    try:
        text = upload.read().decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("The CSV must be encoded as UTF-8.") from exc

    reader = csv.DictReader(io.StringIO(text))
    required = {"review_id", "date", "city", "platform", "rating", "review_text"}
    headers = {header.strip().lower() for header in (reader.fieldnames or []) if header}
    if not required.issubset(headers):
        missing = ", ".join(sorted(required - headers))
        raise ValueError(f"CSV is missing required columns: {missing}.")

    rows = []
    seen_ids = set()
    for line_number, raw in enumerate(reader, start=2):
        if len(rows) >= 1000:
            raise ValueError("A single import can contain at most 1,000 reviews.")
        if None in raw or any(isinstance(value, list) for value in raw.values()):
            raise ValueError(f"Row {line_number} has more columns than the CSV header.")
        row = {(key or "").strip().lower(): (value or "").strip() for key, value in raw.items()}
        review_id = row.get("review_id", "")
        if not review_id:
            raise ValueError(f"Row {line_number} has no review_id.")
        if review_id in seen_ids:
            raise ValueError(f"Duplicate review_id {review_id!r} in the uploaded CSV.")
        seen_ids.add(review_id)

        try:
            review_date = datetime.strptime(row.get("date", ""), "%Y-%m-%d").date()
            rating = int(row.get("rating", ""))
        except ValueError as exc:
            raise ValueError(f"Row {line_number} has an invalid date or rating.") from exc
        if not 1 <= rating <= 5:
            raise ValueError(f"Row {line_number} rating must be between 1 and 5.")

        rows.append(
            {
                "review_id": review_id,
                "date": review_date,
                "city": row.get("city", ""),
                "platform": row.get("platform", ""),
                "rating": rating,
                "review_text": row.get("review_text", ""),
            }
        )

    if not rows:
        raise ValueError("The uploaded CSV contains no reviews.")
    return rows


@api_view(["POST"])
@parser_classes([MultiPartParser, FormParser])
def import_reviews(request):
    upload = request.FILES.get("file")
    if upload is None:
        return Response({"error": "Upload the CSV in the multipart field named 'file'."}, status=400)
    try:
        with transaction.atomic():
            rows = _parse_csv(upload)
            # Each upload is the active dataset. Replacing old batches makes
            # re-imports and container restarts free of stale dashboard data.
            ImportBatch.objects.all().delete()
            batch = ImportBatch.objects.create(review_count=len(rows))
            Review.objects.bulk_create([Review(batch=batch, **row) for row in rows], batch_size=500)
    except ValueError as exc:
        return Response({"error": str(exc)}, status=400)
    except IntegrityError:
        return Response(
            {"error": "One or more review IDs already exist; no reviews were imported."},
            status=status.HTTP_409_CONFLICT,
        )
    return Response(
        {
            "batch_id": batch.id,
            "status": batch.status,
            "review_count": batch.review_count,
            "message": "Import accepted; theme analysis is queued.",
        },
        status=status.HTTP_202_ACCEPTED,
    )


@api_view(["GET"])
def export_labels(request):
    active = ImportBatch.objects.filter(
        status__in=[ImportBatch.Status.QUEUED, ImportBatch.Status.PROCESSING]
    ).exists()
    if active:
        return Response({"status": "processing"}, status=status.HTTP_202_ACCEPTED)

    latest = ImportBatch.objects.first()
    if latest and latest.status == ImportBatch.Status.FAILED:
        return Response(
            {"status": "failed", "error": latest.error_message},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["review_id", "theme", "sub_theme", "sentiment"])
    labels = ReviewLabel.objects.filter(review__batch__status__in=LABEL_AVAILABLE_STATUSES)
    for label in labels.select_related("review").order_by("review__review_id", "theme"):
        writer.writerow([label.review.review_id, label.theme, label.sub_theme, label.sentiment])
    response = HttpResponse(output.getvalue(), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="labels.csv"'
    return response


@api_view(["GET"])
def dashboard(request):
    completed_reviews = Review.objects.filter(
        batch__status__in=LABEL_AVAILABLE_STATUSES,
        labels__isnull=False,
    ).distinct()
    label_groups = (
        ReviewLabel.objects.filter(review__batch__status__in=LABEL_AVAILABLE_STATUSES)
        .values("theme", "sub_theme")
        .annotate(
            total=Count("review_id"),
            positive=Count("id", filter=Q(sentiment=ReviewLabel.Sentiment.POSITIVE)),
            negative=Count("id", filter=Q(sentiment=ReviewLabel.Sentiment.NEGATIVE)),
            neutral=Count("id", filter=Q(sentiment=ReviewLabel.Sentiment.NEUTRAL)),
        )
        .order_by("theme", "sub_theme")
    )

    themes = {}
    for group in label_groups:
        theme = themes.setdefault(
            group["theme"],
            {"name": group["theme"], "total": 0, "positive": 0, "negative": 0, "neutral": 0, "sub_themes": []},
        )
        for key in ("total", "positive", "negative", "neutral"):
            theme[key] += group[key]
        theme["sub_themes"].append(
            {
                "name": group["sub_theme"],
                "total": group["total"],
                "positive": group["positive"],
                "negative": group["negative"],
                "neutral": group["neutral"],
            }
        )

    monthly = (
        completed_reviews.annotate(month=TruncMonth("date"))
        .values("month")
        .annotate(total=Count("id", distinct=True))
        .order_by("month")
    )
    batch = ImportBatch.objects.first()
    return Response(
        {
            "status": batch.status if batch else "empty",
            "llm_configured": settings.LLM_CONFIGURED,
            "total_reviews": completed_reviews.count(),
            "themes": sorted(themes.values(), key=lambda theme: theme["total"], reverse=True),
            "monthly_trend": [
                {"month": row["month"].strftime("%Y-%m"), "total": row["total"]}
                for row in monthly
                if row["month"]
            ],
            "filters": {
                "cities": list(completed_reviews.order_by().values_list("city", flat=True).distinct()),
                "platforms": list(
                    completed_reviews.order_by().values_list("platform", flat=True).distinct()
                ),
                "ratings": list(
                    completed_reviews.order_by().values_list("rating", flat=True).distinct().order_by("rating")
                ),
            },
        }
    )


@api_view(["POST"])
def ask(request):
    question = str(request.data.get("question", "")).strip()
    if not question:
        return Response({"error": "question is required."}, status=400)

    labels = ReviewLabel.objects.filter(review__batch__status__in=LABEL_AVAILABLE_STATUSES)
    if not labels.exists():
        return Response(
            {
                "answer": "There is not enough analyzed review data to answer that yet.",
                "evidence_review_ids": [],
            }
        )

    words = question.lower()
    sentiment = None
    if "negative" in words or "bad" in words or "complaint" in words:
        sentiment = ReviewLabel.Sentiment.NEGATIVE
    elif "positive" in words or "good" in words or "praise" in words:
        sentiment = ReviewLabel.Sentiment.POSITIVE

    matches = labels
    if sentiment:
        matches = matches.filter(sentiment=sentiment)

    theme_names = list(labels.exclude(theme="NONE").values_list("theme", flat=True).distinct())
    theme = next((name for name in theme_names if name.lower() in words), None)
    if theme:
        matches = matches.filter(theme=theme)

    count = matches.values("review_id").distinct().count()
    evidence = list(
        matches.select_related("review")
        .order_by("-review__date", "review__review_id")
        .values_list("review__review_id", flat=True)
        .distinct()[:10]
    )
    subject = theme or "analyzed themes"
    if sentiment:
        answer = f"{count} reviews mention {subject} with {sentiment} sentiment."
    else:
        answer = f"{count} reviews mention {subject}."
    return Response({"answer": answer, "evidence_review_ids": evidence})


@api_view(["GET"])
def review_list(request):
    labels = ReviewLabel.objects.filter(
        review__batch__status__in=LABEL_AVAILABLE_STATUSES
    ).select_related("review")
    for parameter, field in (("theme", "theme"), ("sub_theme", "sub_theme")):
        value = request.query_params.get(parameter)
        if value:
            labels = labels.filter(**{field: value})

    for parameter, field in (("city", "review__city"), ("platform", "review__platform")):
        value = request.query_params.get(parameter)
        if value:
            labels = labels.filter(**{field: value})

    month = request.query_params.get("month")
    if month:
        try:
            month_date = datetime.strptime(month, "%Y-%m").date()
        except ValueError:
            return Response({"error": "month must use YYYY-MM format."}, status=400)
        labels = labels.filter(review__date__year=month_date.year, review__date__month=month_date.month)

    rating = request.query_params.get("rating")
    if rating:
        try:
            rating_value = int(rating)
        except ValueError:
            return Response({"error": "rating must be an integer from 1 to 5."}, status=400)
        if not 1 <= rating_value <= 5:
            return Response({"error": "rating must be an integer from 1 to 5."}, status=400)
        labels = labels.filter(review__rating=rating_value)

    try:
        page = max(1, int(request.query_params.get("page", "1")))
    except ValueError:
        return Response({"error": "page must be a positive integer."}, status=400)
    page_size = 50
    total = labels.count()
    page_labels = labels.order_by("review__date", "review__review_id", "theme")[
        (page - 1) * page_size : page * page_size
    ]
    results = [
        {
            "review_id": label.review.review_id,
            "date": label.review.date.isoformat(),
            "city": label.review.city,
            "platform": label.review.platform,
            "rating": label.review.rating,
            "review_text": label.review.review_text,
            "theme": label.theme,
            "sub_theme": label.sub_theme,
            "sentiment": label.sentiment,
        }
        for label in page_labels
    ]
    return Response({"results": results, "total": total, "page": page, "page_size": page_size})
