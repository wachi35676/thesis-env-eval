package engine.ufa;

import com.ardor3d.util.ReadOnlyTimer;
import com.ardor3d.util.Timer;

/** Main-loop timer. Disarmed: the shipped Ardor3D Timer. Armed: the hook's virtual clock. */
public final class UfaTimer implements ReadOnlyTimer {

    private final Timer real = UfaHook.ON ? null : new Timer();
    private double tpf = 0.0;

    public void update() {
        if (real != null)
            real.update();
        else
            tpf = UfaHook.frameSeconds();
    }

    @Override public double getTimeInSeconds() { return real != null ? real.getTimeInSeconds() : UfaHook.nanoTime() * 1e-9; }
    @Override public long getTime() { return real != null ? real.getTime() : UfaHook.nanoTime(); }
    @Override public long getResolution() { return real != null ? real.getResolution() : 1000000000L; }
    @Override public double getFrameRate() { return real != null ? real.getFrameRate() : (tpf > 0 ? 1.0 / tpf : 0.0); }
    @Override public double getTimePerFrame() { return real != null ? real.getTimePerFrame() : tpf; }
}
