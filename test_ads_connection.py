from google.ads.googleads.client import GoogleAdsClient


def main():
    try:
        client = GoogleAdsClient.load_from_storage("google-ads.yaml")

        customer_service = client.get_service("CustomerService")
        accessible_customers = customer_service.list_accessible_customers()

        print("Google Ads connection successful ✅")
        print("Accessible customers:")

        for resource_name in accessible_customers.resource_names:
            print(resource_name)

    except Exception as e:
        print("Google Ads connection failed ❌")
        print(type(e).__name__)
        print(e)


if __name__ == "__main__":
    main()