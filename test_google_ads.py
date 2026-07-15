try:
    from google.ads.googleads.client import GoogleAdsClient
    print("Google Ads library imported successfully ✅")
except Exception as e:
    print("Google Ads library import failed ❌")
    print(e)