import { useEffect, useState } from 'react';
import { Award, CheckCircle2, Crown, Flame, Rocket, Sparkles, TrendingUp, Trophy } from 'lucide-react';
import { api } from '../api';

const ICON_MAP = {
  rocket: Rocket,
  'check-circle': CheckCircle2,
  crown: Crown,
  trophy: Trophy,
  'trending-up': TrendingUp,
  flame: Flame,
  sparkles: Sparkles,
};

export default function StudentProgress({ student }) {
  const [progress, setProgress] = useState(null);
  const [achData, setAchData] = useState({ achievements: [], earned_count: 0, total_count: 0 });
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    Promise.all([
      api.getMyProgress().catch(() => null),
      api.getMyAchievements().catch(() => ({ achievements: [], earned_count: 0, total_count: 0 })),
    ])
      .then(([p, a]) => {
        setProgress(p);
        setAchData(a || { achievements: [], earned_count: 0, total_count: 0 });
      })
      .finally(() => setLoading(false));
  }, [student?.id]);

  if (loading) {
    return <div className="card" style={{ padding: 40, textAlign: 'center' }}>Loading your progress & achievements...</div>;
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
      <div
        style={{
          background: 'linear-gradient(130deg, #fdf2f8 0%, #ede9fe 52%, #fef3c7 100%)',
          color: '#312e81',
          border: '1.5px solid #f5d0fe',
          borderRadius: 22,
          padding: '26px 30px',
        }}
      >
        <div style={{ fontSize: '0.76rem', fontWeight: 700, color: '#be185d', textTransform: 'uppercase', letterSpacing: '0.06em' }}>
          Progress & Achievements
        </div>
        <h2 style={{ fontSize: '1.5rem', fontWeight: 800, marginTop: 4 }}>
          {student ? `${student.name}'s Learning Journey ✨` : 'Your Learning Journey ✨'}
        </h2>
        <p style={{ color: '#4c1d95', marginTop: 4, fontSize: '0.9rem' }}>
          Real badges, streaks, and mastery statistics computed strictly from your submitted examinations.
        </p>
      </div>

      <div className="stats-grid" style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 14 }}>
        <div className="card ln-hover-card">
          <div style={{ fontSize: '0.78rem', color: '#64748b' }}>Exams Completed</div>
          <div style={{ fontSize: '1.8rem', fontWeight: 800, color: '#4f46e5' }}>{progress?.tests_completed || 0}</div>
        </div>
        <div className="card ln-hover-card">
          <div style={{ fontSize: '0.78rem', color: '#64748b' }}>Average Score</div>
          <div style={{ fontSize: '1.8rem', fontWeight: 800, color: '#0d9488' }}>{progress?.average_percentage || 0}%</div>
        </div>
        <div className="card ln-hover-card">
          <div style={{ fontSize: '0.78rem', color: '#64748b' }}>Best Score</div>
          <div style={{ fontSize: '1.8rem', fontWeight: 800, color: '#f59e0b' }}>{progress?.best_percentage || 0}%</div>
        </div>
        <div className="card ln-hover-card">
          <div style={{ fontSize: '0.78rem', color: '#64748b' }}>Badges Earned</div>
          <div style={{ fontSize: '1.8rem', fontWeight: 800, color: '#ec4899' }}>
            {achData.earned_count || 0} / {achData.total_count || 0}
          </div>
        </div>
      </div>

      <div className="card">
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 14 }}>
          <Award size={20} color="#f59e0b" />
          <h3 style={{ fontWeight: 800, color: '#0b1536' }}>Achievements</h3>
        </div>
        <div className="ln-ach-grid">
          {(achData.achievements || []).map((a) => {
            const Icon = ICON_MAP[a.icon] || Award;
            return (
              <div key={a.code} className={`ln-ach-card ${a.earned ? 'earned' : ''}`} style={{ opacity: a.earned ? 1 : 0.62 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                  <div style={{ width: 40, height: 40, borderRadius: 12, background: a.earned ? a.color : '#e2e8f0', color: a.earned ? '#fff' : '#64748b', display: 'grid', placeItems: 'center' }}>
                    <Icon size={20} />
                  </div>
                  <div>
                    <div style={{ fontWeight: 700, fontSize: '0.9rem', color: '#0b1536' }}>{a.title}</div>
                    <div style={{ fontSize: '0.72rem', fontWeight: 700, color: a.earned ? '#d97706' : '#94a3b8' }}>
                      {a.earned ? 'EARNED' : 'LOCKED'}
                    </div>
                  </div>
                </div>
                <p style={{ fontSize: '0.8rem', color: '#475569', marginTop: 10 }}>{a.description}</p>
              </div>
            );
          })}
        </div>
      </div>

      <div className="card">
        <h3 style={{ fontWeight: 800, color: '#0b1536', marginBottom: 12 }}>Subject Mastery</h3>
        {!progress?.subject_mastery?.length ? (
          <p style={{ color: '#64748b', fontSize: '0.9rem' }}>
            Complete a mock examination to see your real subject-wise mastery breakdown.
          </p>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            {progress.subject_mastery.map((m) => (
              <div key={m.subject}>
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.86rem', fontWeight: 600, marginBottom: 6 }}>
                  <span>{m.subject} ({m.attempts} attempt{m.attempts > 1 ? 's' : ''})</span>
                  <span style={{ color: '#4f46e5' }}>Avg {m.average_percentage}% • Best {m.best_percentage}%</span>
                </div>
                <div className="ln-progress-track">
                  <div className="ln-progress-fill" style={{ width: `${Math.min(100, m.average_percentage)}%` }} />
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
