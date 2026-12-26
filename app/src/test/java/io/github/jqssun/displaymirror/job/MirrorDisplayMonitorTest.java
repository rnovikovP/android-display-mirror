package io.github.jqssun.displaymirror.job;

import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

public class MirrorDisplayMonitorTest {
  @Test
  public void acceptsEachManagedDisplay() {
    assertTrue(MirrorDisplayMonitor.isManagedDisplay(15, 15, 16, 17));
    assertTrue(MirrorDisplayMonitor.isManagedDisplay(16, 15, 16, 17));
    assertTrue(MirrorDisplayMonitor.isManagedDisplay(17, 15, 16, 17));
  }

  @Test
  public void rejectsUnrelatedDisplaysDuringAirPlay() {
    for (int displayId = 16; displayId <= 167; displayId++) {
      assertFalse(MirrorDisplayMonitor.isManagedDisplay(displayId, 15, -1, -1));
    }
  }

  @Test
  public void rejectsDefaultAndUnsetIds() {
    assertFalse(MirrorDisplayMonitor.isManagedDisplay(0, 0, -1, -1));
    assertFalse(MirrorDisplayMonitor.isManagedDisplay(-1, -1, -1, -1));
    assertFalse(MirrorDisplayMonitor.isManagedDisplay(15, -1, -1, -1));
  }
}
