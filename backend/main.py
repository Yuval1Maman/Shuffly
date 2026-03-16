from fastapi import FastAPI, Depends, HTTPException, Request
from pydantic import BaseModel
from fastapi.responses import RedirectResponse, StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from dotenv import load_dotenv
import os
import json
import spotipy
from spotipy.oauth2 import SpotifyOAuth
from starlette.middleware.sessions import SessionMiddleware
from spotify_utils import SpotifyManager

# Pydantic Model for the incoming React request payload
class ProcessRequest(BaseModel):
    playlist_id: str
    genres: str

# Load environment variables
load_dotenv()

app = FastAPI(title="Shuffly API")

# Add Session Middleware for storing access tokens
# We must explicitly set same_site="lax" or "none" (none requires https) because 
# the React app runs on a different port (origin) than the FastAPI server.
app.add_middleware(
    SessionMiddleware,
    secret_key=os.getenv("SECRET_KEY", "fallback_secret_key_for_dev_change_me"),
    same_site="lax",
    https_only=False
)

# CORS configuration to allow requests from the React frontend
frontend_url = os.getenv("FRONTEND_URL", "http://127.0.0.1:5173")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[frontend_url],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

def get_spotify_oauth():
    """Returns the SpotifyOAuth instance for authentication."""
    return SpotifyOAuth(
        client_id=os.getenv("SPOTIPY_CLIENT_ID"),
        client_secret=os.getenv("SPOTIPY_CLIENT_SECRET"),
        redirect_uri=os.getenv("SPOTIPY_REDIRECT_URI", "http://127.0.0.1:8080/api/callback"),
        scope="user-read-private playlist-read-private playlist-read-collaborative playlist-modify-private playlist-modify-public user-library-read",
        show_dialog=True
    )

@app.get("/api/login")
def login():
    """Redirects the user to Spotify's authorization page."""
    import glob
    for cache_file in glob.glob(".cache*"):
        try:
            os.remove(cache_file)
        except:
            pass
            
    sp_oauth = get_spotify_oauth()
    auth_url = sp_oauth.get_authorize_url()
    return RedirectResponse(auth_url)

@app.get("/api/callback")
def callback(request: Request, code: str = None, error: str = None):
    """Handles the callback from Spotify and retrieves the access token."""
    if error:
        raise HTTPException(status_code=400, detail=f"Spotify Auth Error: {error}")
    if not code:
        raise HTTPException(status_code=400, detail="Authorization code is missing")
    
    sp_oauth = get_spotify_oauth()
    try:
        token_info = sp_oauth.get_access_token(code)
        # Store token in session (in a production app, use a DB or encrypted cookie)
        request.session["spotify_token"] = token_info["access_token"]
        
        # Redirect back to frontend
        frontend_redirect_url = f"{frontend_url}/?login=success"
        return RedirectResponse(frontend_redirect_url)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.get("/api/me")
def get_current_user(request: Request):
    """Returns the currently logged in Spotify user profile."""
    token = request.session.get("spotify_token")
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated with Spotify")
    
    try:
        sp = spotipy.Spotify(auth=token)
        user_info = sp.current_user()
        return {
            "id": user_info["id"],
            "display_name": user_info["display_name"],
            "images": user_info.get("images", [])
        }
    except Exception as e:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

@app.post("/api/logout")
def logout(request: Request):
    """Clears the session token."""
    request.session.pop("spotify_token", None)
    
    import glob
    for cache_file in glob.glob(".cache*"):
        try:
            os.remove(cache_file)
        except:
            pass
            
    return {"message": "Logged out successfully"}

@app.get("/api/playlists")
def get_user_playlists(request: Request):
    """Returns a list of all playlists available to the user."""
    token = request.session.get("spotify_token")
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated with Spotify")
        
    try:
        manager = SpotifyManager(token=token)
        playlists = manager.get_user_playlists()
        
        # Format the data for the frontend
        user_info = manager.sp.current_user()
        user_id = user_info.get("id")
        
        formatted_playlists = []
        for pl in playlists:
            if pl: # Some playlists might be None if the API hits an edge case
                image_url = pl['images'][0]['url'] if pl.get('images') and len(pl['images']) > 0 else None
                owner_id = pl.get('owner', {}).get('id') if pl.get('owner') else None
                formatted_playlists.append({
                    "id": pl.get('id'),
                    "name": pl.get('name', 'Unknown'),
                    "image_url": image_url,
                    "tracks_total": pl.get('custom_total_tracks', 0),
                    "is_owner": str(owner_id) == str(user_id) if owner_id else False
                })
        return formatted_playlists
    except spotipy.SpotifyException as e:
        raise HTTPException(status_code=e.http_status, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

@app.post("/api/process")
def process_playlist(payload: ProcessRequest, request: Request):
    """The main engine: reads the playlist, filters with AI, and streams progress back via SSE."""
    token = request.session.get("spotify_token")
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated with Spotify")
        
    async def process_generator():
        try:
            manager = SpotifyManager(token=token)
            
            # Get the User ID
            user_info = manager.sp.current_user()
            user_id = user_info['id']
                
            # 1. Fetch original playlist metadata
            playlist_id = payload.playlist_id
            playlist_metadata = manager.sp.playlist(playlist_id, fields="name")
            original_name = playlist_metadata['name']
            
            # 2. Fetch all tracks
            tracks = manager.get_playlist_tracks(playlist_id)
            total_tracks = len(tracks)
            
            if total_tracks == 0:
                yield f"data: {json.dumps({'status': 'error', 'message': 'No tracks found in playlist.'})}\n\n"
                return
                
            yield f"data: {json.dumps({'status': 'progress', 'processed': 0, 'total': total_tracks})}\n\n"
            
            
            # 3. Filter using AI Generator
            async for update in manager.filter_tracks_with_ai_generator(tracks, payload.genres, request=request):
                final_matching_uris = update["matching_uris"]
                yield f"data: {json.dumps({'status': 'progress', 'processed': update['processed'], 'total': update['total']})}\n\n"
            
            if await request.is_disconnected():
                print("Client disconnected after AI filtering. Skipping playlist creation.")
                return
                
            # 4. Create new playlist
            results = manager.create_playlist_from_uris(user_id, payload.genres, final_matching_uris)
            
            yield f"data: {json.dumps({'status': 'success', 'playlists_created': results, 'total_processed': total_tracks, 'matched': len(final_matching_uris)})}\n\n"
            
        except spotipy.SpotifyException as e:
            yield f"data: {json.dumps({'status': 'error', 'message': str(e)})}\n\n"
        except Exception as e:
            if "GROQ_API_KEY" in str(e):
                yield f"data: {json.dumps({'status': 'error', 'message': 'GROQ_API_KEY not found in .env'})}\n\n"
            else:
                yield f"data: {json.dumps({'status': 'error', 'message': str(e)})}\n\n"

    return StreamingResponse(process_generator(), media_type="text/event-stream")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="127.0.0.1", port=8080, reload=True)
