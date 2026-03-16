import { useState, useEffect, useRef } from 'react';

function App() {
  const [isLoggedIn, setIsLoggedIn] = useState(false);
  const [isLoading, setIsLoading] = useState(false);

  // Data State
  const [userProfile, setUserProfile] = useState(null);
  const [playlists, setPlaylists] = useState([]);

  // Form State
  const [selectedPlaylistId, setSelectedPlaylistId] = useState('');
  const [genres, setGenres] = useState('');
  const abortControllerRef = useRef(null);

  // UI State
  const [error, setError] = useState('');
  const [result, setResult] = useState(null);
  const [analyzeProgress, setAnalyzeProgress] = useState('');

  useEffect(() => {
    const urlParams = new URLSearchParams(window.location.search);
    if (urlParams.get('login') === 'success') {
      setIsLoggedIn(true);
      window.history.replaceState({}, document.title, "/");
    }
  }, []);

  // Fetch Profile & Playlists once logged in
  useEffect(() => {
    if (isLoggedIn) {
      fetchUserData();
    }
  }, [isLoggedIn]);

  const fetchUserData = async () => {
    try {
      // 1. Fetch Profile
      const profileRes = await fetch('/api/me', { credentials: 'include' });
      if (!profileRes.ok) throw new Error("Failed to fetch profile");
      const profileData = await profileRes.json();
      setUserProfile(profileData);

      // 2. Fetch Playlists
      const playlistsRes = await fetch('/api/playlists', { credentials: 'include' });
      if (!playlistsRes.ok) throw new Error("Failed to fetch playlists");
      const playlistsData = await playlistsRes.json();
      setPlaylists(playlistsData);

    } catch (err) {
      console.error(err);
      setError("Failed to load user data. You may need to log in again.");
      setIsLoggedIn(false);
    }
  };

  const handleLogin = () => {
    // Navigate via the local proxy
    window.location.href = '/api/login';
  };

  const handleLogout = async () => {
    try {
      await fetch('/api/logout', { method: 'POST', credentials: 'include' });
    } catch (e) {
      console.error(e);
    }
    setIsLoggedIn(false);
    setUserProfile(null);
    setPlaylists([]);
    window.location.href = '/';
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError('');
    setResult(null);
    setAnalyzeProgress('');

    if (!selectedPlaylistId || !genres) {
      setError('Please select a playlist and enter genres.');
      return;
    }

    setIsLoading(true);
    abortControllerRef.current = new AbortController();

    try {
      const response = await fetch('/api/process', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal: abortControllerRef.current.signal,
        credentials: 'include',
        body: JSON.stringify({
          playlist_id: selectedPlaylistId,
          genres: genres
        }),
      });

      if (!response.ok) {
        let errStr = 'Failed to process playlist';
        try { const data = await response.json(); errStr = data.detail; } catch { }
        throw new Error(errStr);
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder("utf-8");

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;

        const chunk = decoder.decode(value, { stream: true });
        const lines = chunk.split('\n\n');

        for (const line of lines) {
          if (line.trim().startsWith('data:')) {
            const dataStr = line.replace('data:', '').trim();
            if (!dataStr) continue;

            try {
              const data = JSON.parse(dataStr);
              if (data.status === 'progress') {
                if (data.waiting) {
                  setAnalyzeProgress(`Rate limit! Pausing for ${data.wait_time}s... (${data.processed}/${data.total})`);
                } else {
                  setAnalyzeProgress(`Analyzing tracks with: ${data.processed}/${data.total}`);
                }
              } else if (data.status === 'success') {
                setResult({
                  message: `Processed ${data.total_processed} tracks. Match found for ${data.matched} tracks.`,
                  playlists_created: data.playlists_created
                });
              } else if (data.status === 'error') {
                throw new Error(data.message);
              }
            } catch (err) {
              if (err.message && err.message !== "Unexpected end of JSON input") {
                throw err;
              }
            }
          }
        }
      }
    } catch (err) {
      if (err.name === 'AbortError') {
        console.log("Analysis cancelled by user");
        // Silently ignore AbortError as it's a user-initiated cancellation
        return;
      }
      setError(err.message);
      if (err.message && err.message.toLowerCase().includes('not authenticated')) {
        setIsLoggedIn(false);
      }
    } finally {
      setIsLoading(false);
      setAnalyzeProgress('');
      abortControllerRef.current = null;
    }
  };

  const handleCancel = () => {
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
    }
  };

  return (
    <>
      <div className="blob blob-1"></div>
      <div className="blob blob-2"></div>

      <div className="glass-container" style={{ maxWidth: isLoggedIn ? '800px' : '500px' }}>

        {/* Dynamic Header */}
        {isLoggedIn && userProfile ? (
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: '20px' }}>
            <div>
              <h1 style={{ fontSize: '2rem', textAlign: 'left', marginBottom: '4px' }}>Welcome, {userProfile.display_name}!</h1>
              <p className="subtitle" style={{ textAlign: 'left', marginBottom: '0' }}>Select a playlist to analyze and split</p>
            </div>
            <button
              onClick={handleLogout}
              style={{ width: 'auto', padding: '8px 16px', background: 'transparent', border: '1px solid var(--glass-border)', color: '#cbd5e1' }}
            >
              Logout
            </button>
          </div>
        ) : (
          <div>
            <h1>Shuffly</h1>
            <p className="subtitle">The ultimate Spotify genre splitter</p>
          </div>
        )}

        {!isLoggedIn ? (
          <div>
            <p style={{ textAlign: 'center', marginBottom: '24px', color: '#cbd5e1' }}>
              Connect your Spotify account to seamlessly access and split your playlists into hyper-specific genres.
            </p>
            <button onClick={handleLogin}>
              <svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="currentColor"><path d="M12 0C5.4 0 0 5.4 0 12s5.4 12 12 12 12-5.4 12-12S18.66 0 12 0zm5.521 17.34c-.24.359-.66.48-1.021.24-2.82-1.74-6.36-2.101-10.561-1.141-.418.122-.779-.179-.899-.539-.12-.421.18-.78.54-.9 4.56-1.021 8.52-.6 11.64 1.32.42.18.479.659.301 1.02zm1.44-3.3c-.301.42-.84.6-1.262.3-3.239-1.98-8.159-2.58-11.939-1.38-.479.12-1.02-.12-1.14-.6-.12-.48.12-1.021.6-1.141C9.6 9.9 15 10.561 18.72 12.84c.361.181.54.78.241 1.2zm.12-3.36C15.24 8.4 8.82 8.16 5.16 9.301c-.6.179-1.2-.181-1.38-.721-.18-.6.18-1.2.72-1.38 4.2-1.26 11.28-1.02 15.72 1.621.539.3.719 1.02.419 1.56-.299.421-1.02.599-1.559.3z" /></svg>
              Connect with Spotify
            </button>
          </div>
        ) : (
          <form onSubmit={handleSubmit}>
            {error && <div className="error-msg">{error}</div>}

            {/* Playlist Grid Selection */}
            {playlists.length > 0 ? (
              <div className="playlists-grid">
                {playlists.map((pl) => (
                  <div
                    key={pl.id}
                    className={`playlist-card ${selectedPlaylistId === pl.id ? 'selected' : ''} ${!pl.is_owner ? 'disabled' : ''}`}
                    onClick={() => {
                      if (pl.is_owner) setSelectedPlaylistId(pl.id);
                    }}
                  >
                    {pl.image_url ? (
                      <img src={pl.image_url} alt={pl.name} className="playlist-image" />
                    ) : (
                      <div className="playlist-placeholder">🎵</div>
                    )}
                    <div className="playlist-name">{pl.name}</div>
                    <div className="playlist-tracks">
                      {!pl.is_owner ? "ReadOnly" : `${pl.tracks_total} tracks`}
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <div style={{ textAlign: 'center', padding: '20px', color: '#94a3b8' }}>
                <span className="spinner" style={{ display: 'inline-block', marginBottom: '10px' }}></span><br />
                Loading your playlists...
              </div>
            )}

            {/* Input and Submit */}
            <div className="form-group">
              <label htmlFor="genres">Target Genres (comma separated)</label>
              <input
                type="text"
                id="genres"
                placeholder="e.g. pop, rock, rnb, acoustic"
                value={genres}
                onChange={(e) => setGenres(e.target.value)}
                required
                disabled={!selectedPlaylistId}
              />
            </div>

            <button type="submit" disabled={isLoading || !selectedPlaylistId}>
              {isLoading ? (
                <>
                  <span className="spinner" style={{ marginRight: '10px' }}></span>
                  {analyzeProgress || 'Processing...'}
                </>
              ) : (
                'Generate Split Playlists'
              )}
            </button>

            {isLoading && (
              <button
                type="button"
                onClick={handleCancel}
                className="cancel-btn"
                style={{ marginTop: '10px', background: 'transparent', border: '1px solid #ef4444', color: '#ef4444' }}
              >
                Cancel Generation
              </button>
            )}

            {/* Success Message */}
            {result && (
              <div className="success-msg">
                <h3>Success!</h3>
                <p>{result.message}</p>
                {result.playlists_created.length > 0 ? (
                  <ul className="playlist-list">
                    {result.playlists_created.map((p, i) => (
                      <li key={i}>
                        <a href={p.url} target="_blank" rel="noopener noreferrer">{p.name}</a>
                        <span style={{ color: '#94a3b8', fontSize: '0.9rem' }}>{p.track_count} tracks</span>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p style={{ marginTop: '10px', color: '#cbd5e1' }}>No tracks matched the requested genres.</p>
                )}
              </div>
            )}


          </form>
        )}
      </div>
    </>
  )
}

export default App
