import spotipy
import asyncio

class SpotifyManager:
    """Helper class to encapsulate complex Spotify logic."""
    
    def __init__(self, token: str):
        self.sp = spotipy.Spotify(auth=token)
        
    def get_playlist_tracks(self, playlist_id: str):
        """Fetches all tracks from a given playlist, resolving pagination limit of 100."""
        # Spotipy's .playlist_tracks() uses a deprecated Spotify endpoint (/tracks)
        # which returns 403 Forbidden for new apps. We use ._get() to hit the new /items endpoint.
        results = self.sp._get(f"playlists/{playlist_id}/items", limit=100, offset=0, additional_types="track")
        tracks = results['items']
        while results.get('next'):
            results = self.sp.next(results)
            tracks.extend(results['items'])
        return tracks
        
    def get_user_playlists(self) -> list:
        """Fetches all playlists and manually counts elements using /items due to Feb 2026 API changes."""
        results = self.sp.current_user_playlists()
        playlists = results['items']
        while results['next']:
            results = self.sp.next(results)
            playlists.extend(results['items'])
            
        # Due to API deprecations, 'tracks' field might return 0 total. 
        # We must explicitly query the items endpoint for the true total.
        for pl in playlists:
            if pl:
                try:
                    res = self.sp._get(f"playlists/{pl['id']}/items", limit=1, additional_types="track")
                    pl['custom_total_tracks'] = res.get('total', 0)
                except Exception:
                    pl['custom_total_tracks'] = 0
                    
        return playlists
        
    async def filter_tracks_with_ai_generator(self, tracks: list, user_prompt: str, request=None):
        """
        Uses Groq to evaluate an array of tracks based on the PURE VIBE of the prompt.
        Yields progress payloads formatted as dicts suitable for SSE event streams.ing UI.
        Returns the final list of matching track URIs at the very end.
        """
        import os
        import json
        from groq import AsyncGroq
        
        api_key = os.getenv("GROQ_API_KEY")
        if not api_key:
            raise Exception("GROQ_API_KEY not found in .env")
            
        client = AsyncGroq(api_key=api_key)
        matching_uris = []
        total_tracks = len(tracks)
        
        # Batch tracks into groups of 700 to leverage Groq's fast processing
        for i in range(0, total_tracks, 700):
            if request and await request.is_disconnected():
                print("Client disconnected. Aborting AI generator.")
                break
                
            batch = tracks[i:i+700]
            track_strings = []
            for j, item in enumerate(batch):
                track = item.get('track') or item.get('item')
                if not track:
                    if 'name' in item and 'artists' in item:
                        track = item
                    else:
                        continue
                # Safely parse track metadata protecting against Spotify explicit nulls
                title = track.get('name') or 'Unknown'
                artist_list = track.get('artists') or []
                artists = ", ".join([a.get('name') or 'Unknown' for a in artist_list if isinstance(a, dict)])
                
                album = track.get('album') or {}
                release_date = album.get('release_date') or 'Unknown'
                year = release_date[:4] if isinstance(release_date, str) else 'Unknown'
                
                track_strings.append(f"{j}. {title} by {artists} (Released: {year})")
                
            if not track_strings:
                processed = min(i + 300, total_tracks)
                yield {"processed": processed, "total": total_tracks, "matching_uris": list(set(matching_uris))}
                continue
                
            tracks_text = "\n".join(track_strings)
            
            prompt = f'''
            The user wants to filter a Spotify playlist based on the following specific vibe/genre/prompt: "{user_prompt}".
            
            Act as an expert DJ. Evaluate which of the following tracks belong in a playlist described as "{user_prompt}" Based on vibe and melody.
            
            Here are the tracks (indices 0 to {len(batch)-1}):
            {tracks_text}
            
            Return the indices of the tracks that strongly match the requested vibe. Output ONLY a valid JSON object with a single key "indices" containing an array of integers. For example: {{"indices": [0, 2, 5]}}. Return an empty array if none match.
            '''
            
            max_retries = 5
            retries = 0
            while retries < max_retries:
                if request and await request.is_disconnected():
                    print("Client disconnected during retry backoff.")
                    break
                    
                try:
                    response = await client.chat.completions.create(
                        messages=[
                            {
                                "role": "system",
                                "content": "You are a musical expert AI that processes tracks and returns JSON. Always return ONLY JSON format."
                            },
                            {
                                "role": "user",
                                "content": prompt
                            }
                        ],
                        model="llama-3.3-70b-versatile",
                        temperature=0.7,
                        response_format={"type": "json_object"}
                    )
                    
                    text = response.choices[0].message.content.strip()
                    if text.startswith('```json'): text = text[7:]
                    elif text.startswith('```'): text = text[3:]
                    if text.endswith('```'): text = text[:-3]
                    data = json.loads(text.strip())
                    valid_indices = data.get('indices', [])
                        
                    # Map batch indices to URIs
                    for idx in valid_indices:
                        # ensure index is within batch bounds
                        if isinstance(idx, int) and 0 <= idx < len(batch):
                            item = batch[idx]
                            track = item.get('track') or item.get('item')
                            if not track and 'uri' in item:
                                track = item
                            if track and 'uri' in track:
                                matching_uris.append(track['uri'])
                                
                    break # Success, exit retry loop
                                
                except Exception as e:
                    error_msg = str(e)
                    if "429" in error_msg or "rate_limit_exceeded" in error_msg:
                        retries += 1
                        wait_time = 60 * retries
                        print(f"Groq API rate limit hit (429). Retrying in {wait_time}s... (Attempt {retries}/{max_retries})")
                        # Add a UI progress event to inform the user it's waiting
                        if request:
                            yield {"processed": min(i, total_tracks), "total": total_tracks, "matching_uris": list(set(matching_uris)), "waiting": True, "wait_time": wait_time}
                        await asyncio.sleep(wait_time)
                    else:
                        print(f"Groq API error for batch {i}: {e}")
                        raise Exception(f"Groq API Error: {error_msg}")
                        
            if retries >= max_retries:
                raise Exception("Failed to process batch after maximum rate limit retries.")
                
            processed = min(i + 700, total_tracks)
            yield {"processed": processed, "total": total_tracks, "matching_uris": list(set(matching_uris))}
        
    def create_playlist_from_uris(self, user_id: str, prompt: str, track_uris: list):
        """Creates a new playlist named [Prompt] - [Date Time] and adds tracks to it."""
        if not track_uris:
            return []
            
        import datetime
        timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
        playlist_name = f"{prompt.title()} - {timestamp}"
        description = f"Shuffly: Generated using Groq AI for the prompt '{prompt}'. Purely on Vibe."
        
        data = {'name': playlist_name, 'public': False, 'description': description}
        new_pl = self.sp._post("me/playlists", payload=data)
        
        for i in range(0, len(track_uris), 100):
            batch = track_uris[i:i+100]
            self.sp._post(f"playlists/{new_pl['id']}/items", payload={"uris": batch})
            
        return [{
            "name": playlist_name,
            "url": new_pl['external_urls']['spotify'],
            "track_count": len(track_uris)
        }]
