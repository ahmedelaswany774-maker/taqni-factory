import json, os
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

creds = Credentials.from_authorized_user_info(json.loads(os.environ["YT_TOKEN_JSON"]))
yt = build("youtube", "v3", credentials=creds)
body = {
    "snippet": {
        "title": os.environ["TITLE"][:95],
        "description": os.environ.get("DESC", "").replace("\\n", "\n"),
        "categoryId": "28",
        "defaultLanguage": "ar",
        "defaultAudioLanguage": "ar",
    },
    "status": {
        "privacyStatus": os.environ.get("PRIVACY", "public"),
        "selfDeclaredMadeForKids": False,
    },
}
req = yt.videos().insert(part="snippet,status", body=body, media_body=MediaFileUpload("video.mp4", chunksize=-1, resumable=True))
resp = None
while resp is None:
    _, resp = req.next_chunk()
print("VIDEO_ID:", resp["id"])
print("URL: https://www.youtube.com/watch?v=" + resp["id"])
