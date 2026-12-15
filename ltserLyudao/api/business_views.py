from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import BusinessCategory, BusinessCount, BusinessSurvey


class BusinessStatisticsAPIView(APIView):
    """Public village-level summaries; admin is the only editing interface."""

    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        surveys = BusinessSurvey.objects.filter(is_published=True).prefetch_related("counts")
        return Response({
            "categories": list(BusinessCategory.objects.values("id", "name", "name_en")),
            "villages": [{"id": value, "name": label} for value, label in BusinessCount.Village.choices],
            "surveys": [{
                "year": survey.year,
                "counts": [{"village": row.village, "category": row.category_id, "count": row.count}
                           for row in survey.counts.all()],
            } for survey in surveys],
        })
