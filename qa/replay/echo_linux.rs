// Only compiled in the Rust test binary on Linux. The real Linux device (`voice::linux::run_device`) against the
// desktop's sound server, with no bridge and no model: it plays a reply on the default speaker and keeps what the
// default microphone hears.
//
// The microphone must hear the speaker: on a computer, speakers (not headphones) in a quiet room; on a machine without
// audio hardware, a sound server whose default microphone is the monitor of its default (null) speaker, which PipeWire
// picks when there is no microphone. Both tests say which they found and fail when the microphone hears nothing.
use super::*;
use std::time::Instant;

const REPLY_RATE: usize = 24_000;

/// Speech-shaped noise: random samples, loud and quiet in turns of about a syllable, at 24 kHz.
fn reply(seconds: f32) -> Vec<i16> {
    let mut state = 0x2545_f491_u32;
    (0..(seconds * REPLY_RATE as f32) as usize)
        .map(|i| {
            state ^= state << 13;
            state ^= state >> 17;
            state ^= state << 5;
            let noise = (state as i32 >> 16) as f32 / 32768.0;
            let syllable = 0.55 + 0.45 * (i as f32 * std::f32::consts::TAU * 4.0 / REPLY_RATE as f32).sin();
            (noise * syllable * 0.4 * 32767.0) as i16
        })
        .collect()
}

fn rms(samples: &[f32]) -> f64 {
    let sum: f64 = samples.iter().map(|s| (*s as f64).powi(2)).sum();
    (sum / samples.len().max(1) as f64).sqrt()
}

fn db(ratio: f64) -> f64 {
    20.0 * ratio.max(1e-9).log10()
}

struct Run {
    heard: Vec<f32>,
    /// Where in `heard` the reply was first given to the device, and where a cut came (if any).
    reply_at: usize,
    cut_at: Option<usize>,
}

/// Runs the device for one reply. `cut_after`: interrupt the reply that long after it starts.
fn play(cancel_echo: bool, seconds: f32, cut_after: Option<Duration>) -> Run {
    let output: Output = Arc::default();
    let (generation, stopped, overflow) = (AtomicU64::new(0), AtomicBool::new(false), AtomicBool::new(false));
    let heard: Arc<Mutex<Vec<f32>>> = Arc::default();
    let keep = heard.clone();
    let sink: FrameSink = Arc::new(move |frame| keep.lock().unwrap().extend_from_slice(&frame.samples));
    let samples = reply(seconds);
    let (mut reply_at, mut cut_at) = (0, None);
    let result = std::thread::scope(|scope| {
        let device = scope.spawn(|| {
            crate::voice::linux::run_device(sink, output.clone(), &generation, &stopped, &overflow, cancel_echo, None)
        });
        // Let the microphone settle, then say the reply in 100 ms packets at the pace the bridge sends them.
        std::thread::sleep(Duration::from_millis(500));
        reply_at = heard.lock().unwrap().len();
        let begun = Instant::now();
        for (i, chunk) in samples.chunks(REPLY_RATE / 10).enumerate() {
            let due = begun + Duration::from_millis(100 * i as u64);
            std::thread::sleep(due.saturating_duration_since(Instant::now()));
            if cut_after.is_some_and(|after| begun.elapsed() >= after) {
                if cut_at.is_none() {
                    generation.fetch_add(1, Ordering::AcqRel);
                    output.clear();
                    cut_at = Some(heard.lock().unwrap().len());
                }
                continue;
            }
            let bytes: Vec<u8> = chunk.iter().flat_map(|s| s.to_le_bytes()).collect();
            output.push((generation.load(Ordering::Acquire), bytes));
            if device.is_finished() {
                break;
            }
        }
        std::thread::sleep(Duration::from_millis(600));
        stopped.store(true, Ordering::Release);
        device.join().unwrap()
    });
    assert!(result.is_ok(), "the device failed: {result:?}");
    let heard = std::mem::take(&mut *heard.lock().unwrap());
    Run { heard, reply_at, cut_at }
}

const MIC: usize = crate::voice::frames::RATE as usize;

#[test]
#[ignore = "opens the default microphone and speaker; the microphone must hear the speaker"]
fn linux_device_removes_its_own_reply_from_the_microphone() {
    let seconds = 6.0;
    let plain = play(false, seconds, None);
    let cancelled = play(true, seconds, None);
    // Compare the second half of the reply, when the canceller has had time to learn the room.
    let window = |run: &Run| {
        let from = run.reply_at + (seconds as usize * MIC) / 2;
        let to = (run.reply_at + seconds as usize * MIC).min(run.heard.len());
        rms(&run.heard[from.min(to)..to])
    };
    let before = rms(&plain.heard[..plain.reply_at]);
    let (echo, left) = (window(&plain), window(&cancelled));
    println!(
        "RESULT quiet_rms={before:.5} echo_rms={echo:.5} after_cancelling_rms={left:.5} reduction_db={:.1}",
        db(echo / left)
    );
    assert!(echo > before * 4.0 && echo > 0.003, "the microphone does not hear the speaker (echo {echo:.5}, quiet {before:.5})");
    assert!(db(echo / left) >= 15.0, "echo reduced by only {:.1} dB", db(echo / left));
}

#[test]
#[ignore = "opens the default microphone and speaker; the microphone must hear the speaker"]
fn linux_device_cut_silences_the_speaker_at_once() {
    let run = play(false, 4.0, Some(Duration::from_millis(1500)));
    let cut = run.cut_at.expect("cut");
    let talking = rms(&run.heard[run.reply_at + MIC / 2..cut]);
    // What was queued at the speaker plus the sound server's delay must be gone within 300 ms of the cut.
    let after = rms(&run.heard[(cut + MIC * 3 / 10).min(run.heard.len())..(cut + MIC).min(run.heard.len())]);
    println!("RESULT talking_rms={talking:.5} after_cut_rms={after:.5} drop_db={:.1}", db(talking / after));
    assert!(talking > 0.003, "the microphone does not hear the speaker ({talking:.5})");
    assert!(db(talking / after) >= 15.0, "the reply went on after the cut");
}
