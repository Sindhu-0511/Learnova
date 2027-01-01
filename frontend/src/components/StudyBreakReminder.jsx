import { useEffect, useRef, useState } from 'react';
import { Coffee, Pause, Play, Settings, Sparkles, X } from 'lucide-react';

const STORAGE_KEY = 'learnova_study_reminder_prefs';
const IDLE_THRESHOLD_MS = 2 * 60 * 1000; // Pause counting after 2 min of inactivity

function loadPrefs() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw) {
      const p = JSON.parse(raw);
      return {
        studyMinutes: Math.min(180, Math.max(5, Number(p.studyMinutes) || 60)),
        breakMinutes: Math.min(60, Math.max(2, Number(p.breakMinutes) || 10)),
        enabled: p.enabled !== false,
        soundEnabled: p.soundEnabled !== false,
        browserNotify: Boolean(p.browserNotify),
      };
    }
  } catch {
    // ignore storage failures
  }
  return { studyMinutes: 60, breakMinutes: 10, enabled: true, soundEnabled: true, browserNotify: false };
}

function playGentleChime() {
  try {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return;
    const ctx = new AudioCtx();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = 'sine';
    osc.frequency.setValueAtTime(523.25, ctx.currentTime);
    osc.frequency.exponentialRampToValueAtTime(659.25, ctx.currentTime + 0.18);
    gain.gain.setValueAtTime(0.08, ctx.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.65);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start();
    osc.stop(ctx.currentTime + 0.65);
  } catch {
    // ignore audio block
  }
}

function fireBreakNotification(breakMinutes, prefs) {
  if (prefs.soundEnabled) playGentleChime();
  if (prefs.browserNotify && typeof Notification !== 'undefined' && Notification.permission === 'granted') {
    try {
      new Notification('Learnova AI — Time for a break! ✨', {
        body: `Great focus! Take a cozy ${breakMinutes}-minute screen break to stretch and rest your eyes.`,
      });
    } catch {
      // ignore
    }
  }
}

function CuteMascotSvg({ mode = 'study' }) {
  return (
    <svg width="78" height="78" viewBox="0 0 100 100" aria-hidden="true" className="anime-float">
      {/* Pastel aura */}
      <circle cx="50" cy="52" r="42" fill={mode === 'break' ? '#fde7f3' : '#EEEAE0'} />
      {/* Cute sparkles */}
      <path d="M18 24 L20 18 L22 24 L28 26 L22 28 L20 34 L18 28 L12 26 Z" fill="#A77B50" />
      <path d="M80 20 L81.5 16 L83 20 L87 21.5 L83 23 L81.5 27 L80 23 L76 21.5 Z" fill="#D4B999" />
      {/* Hair back */}
      <path d="M25 46 C23 24, 77 24, 75 46 L78 72 C68 78, 32 78, 22 72 Z" fill="#1B2A26" />
      {/* Face */}
      <ellipse cx="50" cy="50" rx="22" ry="20" fill="#fff1e6" />
      {/* Bangs */}
      <path d="M28 44 C34 30, 48 28, 52 38 C56 28, 68 32, 72 44 C64 38, 56 38, 50 42 C44 38, 36 38, 28 44 Z" fill="#1B2A26" />
      {/* Blush cheeks */}
      <ellipse cx="36" cy="55" rx="4.5" ry="2.5" fill="#E0BFB5" opacity="0.7" />
      <ellipse cx="64" cy="55" rx="4.5" ry="2.5" fill="#E0BFB5" opacity="0.7" />
      {/* Eyes */}
      {mode === 'break' ? (
        <>
          <path d="M37 49 Q41 45 45 49" fill="none" stroke="#263B35" strokeWidth="2.6" strokeLinecap="round" />
          <path d="M55 49 Q59 45 63 49" fill="none" stroke="#263B35" strokeWidth="2.6" strokeLinecap="round" />
        </>
      ) : (
        <>
          <circle cx="41" cy="50" r="3.6" fill="#263B35" />
          <circle cx="59" cy="50" r="3.6" fill="#263B35" />
          <circle cx="42.2" cy="48.8" r="1.2" fill="#fff" />
          <circle cx="60.2" cy="48.8" r="1.2" fill="#fff" />
        </>
      )}
      {/* Smile */}
      <path d="M45 58 Q50 63 55 58" fill="none" stroke="#7A3626" strokeWidth="2.2" strokeLinecap="round" />
      {/* Cute ribbon / headphones */}
      <circle cx="27" cy="48" r="5" fill="#A65D45" />
      <circle cx="73" cy="48" r="5" fill="#A65D45" />
      {/* Shoulders / collar */}
      <path d="M32 75 Q50 66 68 75 L72 90 L28 90 Z" fill={mode === 'break' ? '#A77B50' : '#A77B50'} />
      <path d="M43 72 L50 80 L57 72" fill="#fff" />
      {/* Warm tea cup on break mode */}
      {mode === 'break' && (
        <g transform="translate(64 68)">
          <rect x="0" y="6" width="16" height="12" rx="3" fill="#fff" stroke="#A65D45" strokeWidth="1.8" />
          <path d="M16 9 Q21 12 16 15" fill="none" stroke="#A65D45" strokeWidth="1.8" />
          <path d="M5 3 Q7 0 5 -2 M11 3 Q13 0 11 -2" fill="none" stroke="#E0BFB5" strokeWidth="1.5" strokeLinecap="round" />
        </g>
      )}
    </svg>
  );
}

function formatClock(totalSecs) {
  const s = Math.max(0, Math.floor(totalSecs));
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${String(m).padStart(2, '0')}:${String(rem).padStart(2, '0')}`;
}

export default function StudyBreakReminder() {
  const [prefs, setPrefs] = useState(loadPrefs);
  const [elapsedSec, setElapsedSec] = useState(0);
  const [manualPaused, setManualPaused] = useState(false);
  const [isIdle, setIsIdle] = useState(false);
  const [showBreakModal, setShowBreakModal] = useState(false);
  const [breakActive, setBreakActive] = useState(false);
  const [breakLeftSec, setBreakLeftSec] = useState(prefs.breakMinutes * 60);
  const [showSettings, setShowSettings] = useState(false);
  const [draftStudy, setDraftStudy] = useState(prefs.studyMinutes);
  const [draftBreak, setDraftBreak] = useState(prefs.breakMinutes);
  const lastActivityRef = useRef(Date.now());

  useEffect(() => {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(prefs));
    } catch {
      // ignore
    }
  }, [prefs]);

  useEffect(() => {
    const syncPrefs = () => setPrefs(loadPrefs());
    window.addEventListener('learnova-reminder-prefs-changed', syncPrefs);
    return () => window.removeEventListener('learnova-reminder-prefs-changed', syncPrefs);
  }, []);

  // Track user activity so counting automatically pauses during inactivity
  useEffect(() => {
    const bump = () => {
      lastActivityRef.current = Date.now();
      setIsIdle(false);
    };
    const events = ['mousemove', 'mousedown', 'keydown', 'scroll', 'touchstart'];
    events.forEach((ev) => window.addEventListener(ev, bump, { passive: true }));
    const onVis = () => {
      if (document.hidden) {
        setIsIdle(true);
      } else {
        bump();
      }
    };
    document.addEventListener('visibilitychange', onVis);
    return () => {
      events.forEach((ev) => window.removeEventListener(ev, bump));
      document.removeEventListener('visibilitychange', onVis);
    };
  }, []);

  // Active study timer tick
  useEffect(() => {
    if (!prefs.enabled || showBreakModal || breakActive) return;
    const id = window.setInterval(() => {
      if (manualPaused) return;
      const idleNow = document.hidden || Date.now() - lastActivityRef.current >= IDLE_THRESHOLD_MS;
      if (idleNow) {
        setIsIdle(true);
        return;
      }
      setIsIdle(false);
      setElapsedSec((prev) => {
        const next = prev + 1;
        if (next >= prefs.studyMinutes * 60) {
          setShowBreakModal(true);
          setBreakLeftSec(prefs.breakMinutes * 60);
          fireBreakNotification(prefs.breakMinutes, prefs);
          return 0;
        }
        return next;
      });
    }, 1000);
    return () => window.clearInterval(id);
  }, [prefs, manualPaused, showBreakModal, breakActive]);

  // Break countdown tick
  useEffect(() => {
    if (!breakActive) return;
    const id = window.setInterval(() => {
      setBreakLeftSec((prev) => {
        if (prev <= 1) {
          setBreakActive(false);
          setShowBreakModal(false);
          return prefs.breakMinutes * 60;
        }
        return prev - 1;
      });
    }, 1000);
    return () => window.clearInterval(id);
  }, [breakActive, prefs.breakMinutes]);

  const saveSettings = (e) => {
    e.preventDefault();
    const sm = Math.min(180, Math.max(5, Number(draftStudy) || 60));
    const bm = Math.min(60, Math.max(2, Number(draftBreak) || 10));
    setPrefs((p) => ({ ...p, studyMinutes: sm, breakMinutes: bm }));
    setElapsedSec(0);
    setBreakLeftSec(bm * 60);
    setShowSettings(false);
  };

  const paused = manualPaused || isIdle;
  const targetSec = prefs.studyMinutes * 60;

  return (
    <div className="study-reminder-anchor">
      {/* Inline header active study-time pill (zero overlap with content/buttons on desktop & mobile) */}
      <div className="study-pill" role="region" aria-label="Study time reminder">
        <span
          className="study-pill-dot"
          style={{
            background: !prefs.enabled ? '#8C8980' : breakActive ? '#2F4941' : paused ? '#A77B50' : '#526B50',
          }}
          title={!prefs.enabled ? 'Disabled' : breakActive ? 'On break' : paused ? 'Paused (inactive)' : 'Active studying'}
        />
        <Coffee size={15} color="#263B35" />
        <span className="study-pill-text">
          {breakActive
            ? `Break ${formatClock(breakLeftSec)}`
            : `${formatClock(elapsedSec)} / ${prefs.studyMinutes}m`}
          {!breakActive && paused && prefs.enabled ? ' · paused' : ''}
        </span>
        <button
          type="button"
          className="study-pill-btn"
          onClick={() => setManualPaused((p) => !p)}
          title={manualPaused ? 'Resume timer' : 'Pause timer'}
        >
          {manualPaused ? <Play size={13} /> : <Pause size={13} />}
        </button>
        <button
          type="button"
          className="study-pill-btn"
          onClick={() => {
            setDraftStudy(prefs.studyMinutes);
            setDraftBreak(prefs.breakMinutes);
            setShowSettings((s) => !s);
          }}
          title="Customize study reminder"
        >
          <Settings size={13} />
        </button>
      </div>

      {/* Settings popover */}
      {showSettings && (
        <form className="study-settings-card" onSubmit={saveSettings}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
            <strong style={{ fontSize: '0.88rem', color: '#1B2A26' }}>
              <Sparkles size={14} style={{ verticalAlign: 'middle', marginRight: 4 }} />
              Study Break Settings
            </strong>
            <button type="button" className="study-pill-btn" onClick={() => setShowSettings(false)}>
              <X size={14} />
            </button>
          </div>
          <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: '0.82rem', marginBottom: 6 }}>
            <input
              type="checkbox"
              checked={prefs.enabled}
              onChange={(e) => setPrefs((p) => ({ ...p, enabled: e.target.checked }))}
            />
            Enable gentle break reminders
          </label>
          <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: '0.82rem', marginBottom: 6 }}>
            <input
              type="checkbox"
              checked={prefs.soundEnabled}
              onChange={(e) => setPrefs((p) => ({ ...p, soundEnabled: e.target.checked }))}
            />
            Optional gentle bell chime
          </label>
          <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: '0.82rem', marginBottom: 8 }}>
            <input
              type="checkbox"
              checked={prefs.browserNotify}
              onChange={async (e) => {
                const want = e.target.checked;
                if (want && typeof Notification !== 'undefined' && Notification.permission === 'default') {
                  try { await Notification.requestPermission(); } catch { /* ignore */ }
                }
                setPrefs((p) => ({ ...p, browserNotify: want }));
              }}
            />
            Browser desktop notification
          </label>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8, marginBottom: 10 }}>
            <div>
              <label style={{ fontSize: '0.75rem', color: '#68665F' }}>Study (min)</label>
              <input
                className="form-input"
                type="number"
                min={5}
                max={180}
                value={draftStudy}
                onChange={(e) => setDraftStudy(e.target.value)}
                style={{ padding: '5px 8px', fontSize: '0.84rem' }}
              />
            </div>
            <div>
              <label style={{ fontSize: '0.75rem', color: '#68665F' }}>Break (min)</label>
              <input
                className="form-input"
                type="number"
                min={2}
                max={60}
                value={draftBreak}
                onChange={(e) => setDraftBreak(e.target.value)}
                style={{ padding: '5px 8px', fontSize: '0.84rem' }}
              />
            </div>
          </div>
          <div style={{ fontSize: '0.72rem', color: '#68665F', marginBottom: 8 }}>
            Timer automatically pauses when you are inactive for 2 minutes or leave this tab.
          </div>
          <div style={{ display: 'flex', gap: 6 }}>
            <button type="submit" className="btn btn-primary btn-sm" style={{ flex: 1 }}>Save</button>
            <button
              type="button"
              className="btn btn-outline btn-sm"
              onClick={() => {
                setShowSettings(false);
                setShowBreakModal(true);
                setBreakLeftSec(prefs.breakMinutes * 60);
              }}
            >
              Take Break
            </button>
          </div>
        </form>
      )}

      {/* Friendly screen-break modal */}
      {showBreakModal && (
        <div className="study-modal-backdrop" role="dialog" aria-modal="true" aria-label="Time for a screen break">
          <div className="study-modal-card">
            <CuteMascotSvg mode="break" />
            <h3 style={{ color: '#1B2A26', marginTop: 8, fontSize: '1.25rem' }}>
              Time for a cozy {prefs.breakMinutes}-min break! ✨
            </h3>
            <p style={{ color: '#68665F', fontSize: '0.9rem', margin: '8px 0 14px' }}>
              Awesome focus! Rest your eyes, stretch your shoulders, and sip some water before your next chapter.
            </p>
            <div style={{ fontSize: '2rem', fontWeight: 800, color: '#263B35', marginBottom: 14 }}>
              {formatClock(breakLeftSec)}
            </div>
            <div style={{ display: 'flex', gap: 8, justifyContent: 'center', flexWrap: 'wrap' }}>
              {!breakActive ? (
                <button type="button" className="btn btn-primary btn-sm" onClick={() => setBreakActive(true)}>
                  Start Break
                </button>
              ) : (
                <button type="button" className="btn btn-outline btn-sm" onClick={() => setBreakActive(false)}>
                  Pause Break
                </button>
              )}
              <button
                type="button"
                className="btn btn-outline btn-sm"
                onClick={() => {
                  setBreakActive(false);
                  setShowBreakModal(false);
                  setElapsedSec(Math.max(0, targetSec - 5 * 60));
                }}
              >
                Snooze 5m
              </button>
              <button
                type="button"
                className="btn btn-outline btn-sm"
                onClick={() => {
                  setBreakActive(false);
                  setShowBreakModal(false);
                  setElapsedSec(0);
                }}
              >
                Back to Studying
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
