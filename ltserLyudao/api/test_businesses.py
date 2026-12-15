from django.contrib import admin
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from rest_framework.test import APIRequestFactory

from .business_views import BusinessStatisticsAPIView
from .models import BusinessCategory, BusinessCount, BusinessSurvey


class BusinessStatisticsTests(TestCase):
    def response_data(self):
        response = BusinessStatisticsAPIView.as_view()(
            APIRequestFactory().get('/api/social_economy/businesses')
        )
        self.assertEqual(response.status_code, 200)
        return response.data

    def test_seed_and_public_village_counts(self):
        data = self.response_data()
        self.assertEqual([row['name'] for row in data['categories']],
                         ['休閒娛樂活動', '伴手禮', '住宿', '租車', '餐飲'])
        survey = data['surveys'][0]
        self.assertEqual(survey['year'], 2024)
        self.assertEqual(len(survey['counts']), 15)
        for village, expected in [('zhongliao', [12, 3, 32, 1, 25]),
                                  ('gongguan', [30, 3, 70, 2, 37]),
                                  ('nanliao', [37, 17, 91, 16, 98])]:
            actual = {row['category']: row['count'] for row in survey['counts']
                      if row['village'] == village}
            self.assertEqual([actual[c['id']] for c in data['categories']], expected)

    def test_drafts_are_hidden_and_published_years_are_newest_first(self):
        draft = BusinessSurvey.objects.create(year=2026)
        self.assertEqual([s['year'] for s in self.response_data()['surveys']], [2024])
        draft.is_published = True
        draft.save()
        data = self.response_data()
        self.assertEqual([s['year'] for s in data['surveys']], [2026, 2024])
        self.assertEqual(data['surveys'][0]['counts'], [])

    def test_zero_is_preserved_and_missing_records_are_not_filled(self):
        survey = BusinessSurvey.objects.create(year=2025, is_published=True)
        category = BusinessCategory.objects.first()
        BusinessCount.objects.create(survey=survey, village='zhongliao', category=category, count=0)
        counts = self.response_data()['surveys'][0]['counts']
        self.assertEqual(counts, [{'village': 'zhongliao', 'category': category.id, 'count': 0}])

    def test_invalid_or_duplicate_counts_are_rejected(self):
        row = BusinessCount.objects.first()
        row.count = -1
        with self.assertRaises(ValidationError):
            row.full_clean()
        with self.assertRaises(IntegrityError), transaction.atomic():
            BusinessCount.objects.create(survey=row.survey, village=row.village,
                                         category=row.category, count=10)

    def test_admin_edits_each_year_and_categories(self):
        self.assertIn(BusinessSurvey, admin.site._registry)
        self.assertIn(BusinessCategory, admin.site._registry)
        survey_admin = admin.site._registry[BusinessSurvey]
        self.assertEqual(survey_admin.inlines[0].model, BusinessCount)
