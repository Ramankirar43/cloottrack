import json
from types import SimpleNamespace
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from .labeling import LabelingError, classify_reviews
from .management.commands.process_imports import process_batch
from .models import ImportBatch, Review, ReviewLabel


class LabelingProviderTests(TestCase):
    @override_settings(
        LLM_PROVIDER="groq",
        LLM_MODEL="openai/gpt-oss-20b",
        GROQ_API_KEY="test-groq-key",
        OPENAI_API_KEY="",
    )
    @patch("reviews.labeling.OpenAI")
    def test_groq_provider_uses_groq_endpoint_and_model(self, openai_client):
        review = Review(review_id="TEST-1", review_text="Delivery was late")
        completion = SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(
                        content=json.dumps(
                            {
                                "labels": [
                                    {
                                        "review_id": "TEST-1",
                                        "theme": "Delivery",
                                        "sub_theme": "Delivery Time",
                                        "sentiment": "negative",
                                    }
                                ]
                            }
                        )
                    )
                )
            ]
        )
        openai_client.return_value.chat.completions.create.return_value = completion

        labels = classify_reviews([review])

        self.assertEqual(len(labels), 1)
        self.assertEqual(labels[0].theme, "Delivery")
        self.assertEqual(
            openai_client.call_args.kwargs["base_url"],
            "https://api.groq.com/openai/v1",
        )
        self.assertEqual(
            openai_client.return_value.chat.completions.create.call_args.kwargs["model"],
            "openai/gpt-oss-20b",
        )
        self.assertNotIn(
            "response_format",
            openai_client.return_value.chat.completions.create.call_args.kwargs,
        )

    @override_settings(
        LLM_PROVIDER="groq",
        LLM_MODEL="openai/gpt-oss-20b",
        GROQ_API_KEY="test-groq-key",
        OPENAI_API_KEY="",
    )
    @patch("reviews.labeling.OpenAI")
    def test_missing_reviews_are_retried_separately(self, openai_client):
        reviews = [
            Review(review_id="TEST-1", review_text="Delivery was late"),
            Review(review_id="TEST-2", review_text="The app crashes"),
        ]

        def completion(review_ids):
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content=json.dumps(
                                {
                                    "labels": [
                                        {
                                            "review_id": review_id,
                                            "theme": "Experience",
                                            "sub_theme": "App",
                                            "sentiment": "negative",
                                        }
                                        for review_id in review_ids
                                    ]
                                }
                            )
                        )
                    )
                ]
            )

        openai_client.return_value.chat.completions.create.side_effect = [
            completion(["TEST-1"]),
            completion(["TEST-2"]),
        ]

        labels = classify_reviews(reviews)

        self.assertEqual({label.review.review_id for label in labels}, {"TEST-1", "TEST-2"})
        self.assertEqual(
            openai_client.return_value.chat.completions.create.call_count,
            2,
        )

    @override_settings(
        LLM_PROVIDER="groq",
        LLM_MODEL="openai/gpt-oss-20b",
        GROQ_API_KEY="test-groq-key",
        OPENAI_API_KEY="",
    )
    @patch("reviews.labeling.OpenAI")
    def test_duplicate_theme_reviews_are_retried(self, openai_client):
        reviews = [
            Review(review_id="TEST-1", review_text="Delivery was late"),
            Review(review_id="TEST-2", review_text="The app crashes"),
        ]

        def completion(review_ids):
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content=json.dumps(
                                {
                                    "labels": [
                                        {
                                            "review_id": review_id,
                                            "theme": "Experience",
                                            "sub_theme": "App",
                                            "sentiment": "negative",
                                        }
                                        for review_id in review_ids
                                    ]
                                }
                            )
                        )
                    )
                ]
            )

        openai_client.return_value.chat.completions.create.side_effect = [
            completion(["TEST-1", "TEST-1", "TEST-2"]),
            completion(["TEST-1"]),
        ]

        labels = classify_reviews(reviews)

        self.assertEqual({label.review.review_id for label in labels}, {"TEST-1", "TEST-2"})
        self.assertEqual(
            openai_client.return_value.chat.completions.create.call_count,
            2,
        )


class ReviewApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def upload(self, content):
        return self.client.post(
            "/api/import",
            {"file": SimpleUploadedFile("reviews.csv", content.encode("utf-8"), content_type="text/csv")},
            format="multipart",
        )

    def test_import_queues_valid_csv_and_export_reports_processing(self):
        response = self.upload(
            "review_id,date,city,platform,rating,review_text\n"
            "TEST-1,2026-01-03,Pune,android,2,Delivery was late\n"
        )

        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.data["review_count"], 1)
        self.assertEqual(Review.objects.count(), 1)
        self.assertEqual(ImportBatch.objects.get().status, ImportBatch.Status.QUEUED)
        self.assertEqual(self.client.get("/api/export/labels.csv").status_code, 202)

    def test_import_rejects_bad_rating_without_creating_records(self):
        response = self.upload(
            "review_id,date,city,platform,rating,review_text\n"
            "TEST-1,2026-01-03,Pune,android,6,Delivery was late\n"
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(Review.objects.count(), 0)
        self.assertEqual(ImportBatch.objects.count(), 0)

    def test_reimport_replaces_previous_dataset(self):
        self.upload(
            "review_id,date,city,platform,rating,review_text\n"
            "OLD-1,2026-01-03,Pune,android,2,Old review\n"
        )
        response = self.upload(
            "review_id,date,city,platform,rating,review_text\n"
            "NEW-1,2026-02-03,Delhi,ios,5,New review\n"
        )

        self.assertEqual(response.status_code, 202)
        self.assertEqual(ImportBatch.objects.count(), 1)
        self.assertEqual(Review.objects.count(), 1)
        self.assertFalse(Review.objects.filter(review_id="OLD-1").exists())

    def test_export_contains_one_row_per_review_theme(self):
        batch = ImportBatch.objects.create(
            status=ImportBatch.Status.COMPLETED,
            review_count=1,
        )
        review = Review.objects.create(
            batch=batch,
            review_id="TEST-1",
            date="2026-01-03",
            city="Pune",
            platform="android",
            rating=2,
            review_text="Delivery was late",
        )
        ReviewLabel.objects.create(
            review=review,
            theme="Delivery",
            sub_theme="Delivery Time",
            sentiment=ReviewLabel.Sentiment.NEGATIVE,
        )

        response = self.client.get("/api/export/labels.csv")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.content.decode("utf-8").splitlines(),
            [
                "review_id,theme,sub_theme,sentiment",
                "TEST-1,Delivery,Delivery Time,negative",
            ],
        )

    def test_dashboard_and_review_filters_use_completed_labels(self):
        batch = ImportBatch.objects.create(
            status=ImportBatch.Status.COMPLETED,
            review_count=1,
        )
        review = Review.objects.create(
            batch=batch,
            review_id="TEST-1",
            date="2026-01-03",
            city="Pune",
            platform="android",
            rating=2,
            review_text="Delivery was late",
        )
        ReviewLabel.objects.create(
            review=review,
            theme="Delivery",
            sub_theme="Delivery Time",
            sentiment=ReviewLabel.Sentiment.NEGATIVE,
        )

        dashboard = self.client.get("/api/dashboard")
        filtered = self.client.get(
            "/api/reviews?theme=Delivery&city=Pune&month=2026-01&rating=2"
        )

        self.assertEqual(dashboard.status_code, 200)
        self.assertEqual(dashboard.data["total_reviews"], 1)
        self.assertEqual(dashboard.data["themes"][0]["negative"], 1)
        self.assertEqual(dashboard.data["monthly_trend"], [{"month": "2026-01", "total": 1}])
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual(filtered.data["total"], 1)
        self.assertEqual(filtered.data["results"][0]["review_id"], "TEST-1")

    def test_partial_batch_exposes_successful_labels_and_reports_failed_reviews(self):
        batch = ImportBatch.objects.create(
            status=ImportBatch.Status.PARTIAL,
            review_count=2,
            error_message="TEST-2: duplicate themes",
        )
        successful_review = Review.objects.create(
            batch=batch,
            review_id="TEST-1",
            date="2026-01-03",
            city="Pune",
            platform="android",
            rating=2,
            review_text="Delivery was late",
        )
        Review.objects.create(
            batch=batch,
            review_id="TEST-2",
            date="2026-01-04",
            city="Pune",
            platform="android",
            rating=1,
            review_text="The app crashes",
        )
        ReviewLabel.objects.create(
            review=successful_review,
            theme="Delivery",
            sub_theme="Delivery Time",
            sentiment=ReviewLabel.Sentiment.NEGATIVE,
        )
        ReviewLabel.objects.create(
            review=successful_review,
            theme="Service",
            sub_theme="Customer Support",
            sentiment=ReviewLabel.Sentiment.NEUTRAL,
        )

        status_response = self.client.get("/api/status")
        dashboard = self.client.get("/api/dashboard")
        reviews = self.client.get("/api/reviews?theme=Delivery")
        export = self.client.get("/api/export/labels.csv")

        self.assertEqual(status_response.data["analyzed_count"], 1)
        self.assertIn("TEST-2", status_response.data["message"])
        self.assertEqual(dashboard.data["total_reviews"], 1)
        self.assertEqual(
            {theme["name"] for theme in dashboard.data["themes"]},
            {"Delivery", "Service"},
        )
        self.assertEqual(dashboard.data["monthly_trend"], [{"month": "2026-01", "total": 1}])
        self.assertEqual(reviews.data["results"][0]["review_id"], "TEST-1")
        self.assertEqual(export.status_code, 200)
        self.assertIn("TEST-1,Delivery,Delivery Time,negative", export.content.decode("utf-8"))

    def test_processing_batch_exposes_labels_as_chunks_finish(self):
        batch = ImportBatch.objects.create(
            status=ImportBatch.Status.PROCESSING,
            review_count=2,
        )
        review = Review.objects.create(
            batch=batch,
            review_id="TEST-1",
            date="2026-01-03",
            city="Pune",
            platform="android",
            rating=2,
            review_text="Delivery was late",
        )
        ReviewLabel.objects.create(
            review=review,
            theme="Delivery",
            sub_theme="Delivery Time",
            sentiment=ReviewLabel.Sentiment.NEGATIVE,
        )

        status_response = self.client.get("/api/status")
        dashboard = self.client.get("/api/dashboard")
        reviews = self.client.get("/api/reviews?theme=Delivery")

        self.assertEqual(status_response.data["analyzed_count"], 1)
        self.assertIn("1 of 2 reviews so far", status_response.data["message"])
        self.assertEqual(dashboard.data["total_reviews"], 1)
        self.assertEqual(reviews.data["results"][0]["review_id"], "TEST-1")


class ImportWorkerTests(TestCase):
    @patch("reviews.management.commands.process_imports.classify_reviews")
    def test_batch_keeps_successful_labels_when_one_review_fails(self, classify):
        batch = ImportBatch.objects.create(review_count=2)
        successful_review = Review.objects.create(
            batch=batch,
            review_id="TEST-1",
            date="2026-01-03",
            city="Pune",
            platform="android",
            rating=2,
            review_text="Delivery was late",
        )
        failed_review = Review.objects.create(
            batch=batch,
            review_id="TEST-2",
            date="2026-01-04",
            city="Pune",
            platform="android",
            rating=1,
            review_text="The app crashes",
        )

        def classify_or_fail(reviews):
            if any(review.review_id == failed_review.review_id for review in reviews):
                raise LabelingError("duplicate themes")
            return [
                ReviewLabel(
                    review=successful_review,
                    theme="Delivery",
                    sub_theme="Delivery Time",
                    sentiment=ReviewLabel.Sentiment.NEGATIVE,
                )
            ]

        classify.side_effect = classify_or_fail
        process_batch(batch)

        batch.refresh_from_db()
        self.assertEqual(batch.status, ImportBatch.Status.PARTIAL)
        self.assertIn("TEST-2", batch.error_message)
        self.assertEqual(
            list(ReviewLabel.objects.values_list("review__review_id", flat=True)),
            ["TEST-1"],
        )
