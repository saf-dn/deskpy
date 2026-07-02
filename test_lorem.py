import urllib.request
try:
    req = urllib.request.Request("https://loremflickr.com/800/600/lamborghini", headers={'User-Agent': 'Mozilla/5.0'})
    response = urllib.request.urlopen(req)
    print("Success, URL:", response.geturl())
except Exception as e:
    print("Error:", e)
