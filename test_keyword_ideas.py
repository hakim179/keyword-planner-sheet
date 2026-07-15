from google.ads.googleads.client import GoogleAdsClient
from google.ads.googleads.errors import GoogleAdsException


CUSTOMER_ID = "2292130719"

# Egypt = 2818
GEO_TARGET_CONSTANT = "geoTargetConstants/2818"

# Arabic = 1019
LANGUAGE_CONSTANT = "languageConstants/1019"


def main():
    client = GoogleAdsClient.load_from_storage("google-ads.yaml")

    keyword_plan_idea_service = client.get_service("KeywordPlanIdeaService")

    request = client.get_type("GenerateKeywordIdeasRequest")
    request.customer_id = CUSTOMER_ID
    request.language = LANGUAGE_CONSTANT
    request.geo_target_constants.append(GEO_TARGET_CONSTANT)
    request.include_adult_keywords = False

    request.keyword_plan_network = (
        client.enums.KeywordPlanNetworkEnum.GOOGLE_SEARCH
    )

    request.keyword_seed.keywords.append("عطر رجالي")

    try:
        response = keyword_plan_idea_service.generate_keyword_ideas(
            request=request
        )

        print("Keyword ideas fetched successfully ✅")
        print("-----------------------------------")

        count = 0

        for idea in response:
            metrics = idea.keyword_idea_metrics

            keyword = idea.text
            avg_monthly_searches = metrics.avg_monthly_searches
            competition = metrics.competition.name
            competition_index = metrics.competition_index

            print(
                keyword,
                "| searches:",
                avg_monthly_searches,
                "| competition:",
                competition,
                "| index:",
                competition_index
            )

            count += 1

            if count >= 20:
                break

        print("-----------------------------------")
        print("Total printed:", count)

    except GoogleAdsException as ex:
        print("Google Ads API error ❌")
        print("Request ID:", ex.request_id)
        print("Status:", ex.error.code().name)

        for error in ex.failure.errors:
            print("Error message:", error.message)

            if error.location:
                for field_path_element in error.location.field_path_elements:
                    print("Field:", field_path_element.field_name)

    except Exception as e:
        print("Unexpected error ❌")
        print(type(e).__name__)
        print(e)


if __name__ == "__main__":
    main()