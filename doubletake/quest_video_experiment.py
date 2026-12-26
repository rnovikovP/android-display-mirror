#!/usr/bin/env python3
"""Quest-only experiment: preserve MediaCodec access units and reduce playout lead.

Apply to the pinned doubletake checkout before build.sh copies it. The ordinary
stream parser, AirPlay 1, receiver-negotiated latency and codec settings remain
unchanged. No changes are made to upstream's submodule ref.
"""
from pathlib import Path

repo = Path(__file__).resolve().parents[1]
go_root = repo / "doubletake/doubletake/internal/airplay"
wrapper = repo / "doubletake/airplaylib/airplaylib.go"
mirror = go_root / "mirror.go"
encoder = repo / "app/src/main/java/io/github/jqssun/displaymirror/airplay/AirPlayEncoder.java"

def replace_once(path, old, new):
    source = path.read_text()
    if source.count(old) != 1:
        raise SystemExit(f"Unexpected pinned source: {path}: {old[:100]!r}")
    path.write_text(source.replace(old, new, 1))

replace_once(go_root / "latency.go",
             "const conservativePlayoutLatency = 500 * time.Millisecond",
             "const conservativePlayoutLatency = 25 * time.Millisecond")
replace_once(wrapper,
             "airplay.SetTargetLatency(100 * time.Millisecond)",
             "airplay.SetTargetLatency(25 * time.Millisecond)")
replace_once(wrapper, '\t"encoding/json"', '\t"encoding/binary"\n\t"encoding/json"')
replace_once(wrapper, "mirror.StreamFrames(ctx, pipeR, 0)", "mirror.StreamAccessUnits(ctx, pipeR)")
replace_once(wrapper,
    '\t// AirPlay 2: StreamFrames on the reader side does NAL parsing, AVCC wrapping, codec-frame packetization and ChaCha20 encryption, so the sender just dumps raw Annex-B into the pipe\n\tif _, err := w.Write(annexBData); err != nil {',
    '''\t// One complete encoded access unit per private, length-prefixed pipe write.
\t// A single Write keeps prefix and payload together even with concurrent senders.
\t// AirPlay framing and encryption are still performed by the stream reader.
\tif len(annexBData) == 0 {
\t\treturn
\t}
\tif len(annexBData) > 16<<20 {
\t\ts.logf("[AIRPLAY] invalid access unit size: %d", len(annexBData))
\t\treturn
\t}
\tpacket := make([]byte, 4+len(annexBData))
\tbinary.BigEndian.PutUint32(packet[:4], uint32(len(annexBData)))
\tcopy(packet[4:], annexBData)
\tif _, err := w.Write(packet); err != nil {''')

replace_once(mirror,
    "func (s *MirrorSession) StreamFrames(ctx context.Context, capture *ScreenCapture, startDelay time.Duration) error {",
    '''func (s *MirrorSession) StreamFrames(ctx context.Context, capture *ScreenCapture, startDelay time.Duration) error {
\treturn s.streamFrames(ctx, capture, startDelay, false)
}

// StreamAccessUnits reads private length-prefixed, complete Android encoder buffers.
func (s *MirrorSession) StreamAccessUnits(ctx context.Context, capture io.Reader) error {
\treturn s.streamFrames(ctx, capture, 0, true)
}

func (s *MirrorSession) streamFrames(ctx context.Context, capture io.Reader, startDelay time.Duration, completeUnits bool) error {''')
replace_once(mirror, "\t\tn, err := capture.Read(buf)",
    '''\t\tvar n int
\t\tvar err error
\t\tif completeUnits {
\t\t\tbuf, err = readQuestAccessUnit(capture, buf)
\t\t\tn = len(buf)
\t\t} else {
\t\t\tn, err = capture.Read(buf)
\t\t}''')
replace_once(mirror, "\t\tnals := parser.Push(buf[:n])",
    '''\t\tvar nals [][]byte
\t\tif completeUnits {
\t\t\tnals, err = parser.pushCompleteAccessUnit(buf[:n])
\t\t\tif err != nil {
\t\t\t\treturn err
\t\t\t}
\t\t} else {
\t\t\tnals = parser.Push(buf[:n])
\t\t}''')
replace_once(mirror,
    '\t\t}\n\t}\n}\n\nfunc min(a, b int) int {',
    '''\t\t}
\t\t// The Android encoder has already identified the end of this access unit;
\t\t// do not wait for the next NAL/start of the next frame to flush it.
\t\tif completeUnits {
\t\t\tif err := flushVCL(); err != nil {
\t\t\t\treturn err
\t\t\t}
\t\t}
\t}
}

func min(a, b int) int {''')
replace_once(mirror, "\tsession := &MirrorSession{",
    '\tdbg("[LATENCY-EXPERIMENT] effective shared AV lead=%v audioSamples=%d; immediate access units enabled", sessionLatency, audioLatencySamples)\n\tsession := &MirrorSession{')

# A MediaCodec partial-frame flag must not be interpreted as a complete access unit.
replace_once(encoder, "    MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();",
    '''    MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();
    java.io.ByteArrayOutputStream partialFrame = null;
    boolean partialKey = false;''')
replace_once(encoder,
    '''          boolean isKey = (info.flags & MediaCodec.BUFFER_FLAG_KEY_FRAME) != 0;
          if (isKey && codecConfig != null) {''',
    '''          boolean isKey = (info.flags & MediaCodec.BUFFER_FLAG_KEY_FRAME) != 0;
          boolean isPartial = (info.flags & MediaCodec.BUFFER_FLAG_PARTIAL_FRAME) != 0;
          if (isPartial || partialFrame != null) {
            if (partialFrame == null) {
              partialFrame = new java.io.ByteArrayOutputStream();
            }
            partialFrame.write(data, 0, data.length);
            partialKey |= isKey;
            if (isPartial) {
              codec.releaseOutputBuffer(idx, false);
              continue;
            }
            data = partialFrame.toByteArray();
            isKey = partialKey;
            partialFrame = null;
            partialKey = false;
          }
          if (isKey && codecConfig != null) {''')

(go_root / "quest_access_unit.go").write_text('''package airplay

import (
    "encoding/binary"
    "fmt"
    "io"
)

// The length prefix is internal to Mirror's pipe, never transmitted to the TV.
// ReadFull handles partial reads and access units larger than the normal 256 KiB buffer.
func readQuestAccessUnit(r io.Reader, reuse []byte) ([]byte, error) {
    var header [4]byte
    if _, err := io.ReadFull(r, header[:]); err != nil {
        return nil, err
    }
    size := binary.BigEndian.Uint32(header[:])
    if size == 0 || size > 16<<20 {
        return nil, fmt.Errorf("invalid access unit size: %d", size)
    }
    if cap(reuse) < int(size) {
        reuse = make([]byte, int(size))
    }
    reuse = reuse[:int(size)]
    if _, err := io.ReadFull(r, reuse); err != nil {
        return nil, err
    }
    return reuse, nil
}

// Parse a complete encoder access unit, including the last Annex-B NAL that
// the incremental parser normally retains until another start code arrives.
func (p *h264Parser) pushCompleteAccessUnit(data []byte) ([][]byte, error) {
    p.buf = append(p.buf[:0], data...)
    defer func() { p.buf = p.buf[:0] }()
    prefix := func(b []byte) int {
        if len(b) >= 4 && b[0] == 0 && b[1] == 0 && b[2] == 0 && b[3] == 1 {
            return 4
        }
        if len(b) >= 3 && b[0] == 0 && b[1] == 0 && b[2] == 1 {
            return 3
        }
        return 0
    }
    if prefix(p.buf) != 0 {
        nals := p.pushAnnexB()
        lastPrefix := prefix(p.buf)
        if lastPrefix == 0 || len(p.buf) <= lastPrefix {
            return nil, fmt.Errorf("incomplete final Annex-B NAL")
        }
        return append(nals, append([]byte(nil), p.buf...)), nil
    }
    // Length-prefixed AVC is also accepted, with strict boundary checks.
    var nals [][]byte
    for len(p.buf) != 0 {
        if len(p.buf) < 4 {
            return nil, fmt.Errorf("truncated AVC NAL length")
        }
        size := int(binary.BigEndian.Uint32(p.buf[:4]))
        if size <= 0 || size > len(p.buf)-4 {
            return nil, fmt.Errorf("invalid AVC NAL size: %d", size)
        }
        nal := make([]byte, 4+size)
        nal[3] = 1
        copy(nal[4:], p.buf[4:4+size])
        nals = append(nals, nal)
        p.buf = p.buf[4+size:]
    }
    return nals, nil
}
''')

(go_root / "quest_access_unit_test.go").write_text('''package airplay

import (
    "bytes"
    "context"
    "encoding/binary"
    "io"
    "net"
    "testing"
    "testing/iotest"
    "time"
)

func questFrame(data []byte) []byte {
    out := make([]byte, 4+len(data))
    binary.BigEndian.PutUint32(out[:4], uint32(len(data)))
    copy(out[4:], data)
    return out
}

func TestQuestAccessUnitLargeAndShortReads(t *testing.T) {
    data := bytes.Repeat([]byte{0xab}, 300*1024)
    got, err := readQuestAccessUnit(iotest.HalfReader(bytes.NewReader(questFrame(data))), make([]byte, 256*1024))
    if err != nil || !bytes.Equal(got, data) {
        t.Fatalf("large access unit: %d bytes, err=%v", len(got), err)
    }
    for _, bad := range [][]byte{{0,0,0,0}, {1,0,0,1}, {0,0,0,3,1}} {
        if _, err := readQuestAccessUnit(bytes.NewReader(bad), nil); err == nil {
            t.Fatal("accepted malformed frame")
        }
    }
}

func TestQuestAccessUnitAnnexBAndAVCC(t *testing.T) {
    p := newH264Parser()
    for _, data := range [][]byte{
        {0,0,0,1,0x41,0x80,0,0,1,0x41,0x40},
        {0,0,0,2,0x41,0x80,0,0,0,2,0x41,0x40},
    } {
        nals, err := p.pushCompleteAccessUnit(data)
        if err != nil || len(nals) != 2 ||
            !bytes.Equal(stripStartCode(nals[0]), []byte{0x41,0x80}) ||
            !bytes.Equal(stripStartCode(nals[1]), []byte{0x41,0x40}) {
            t.Fatalf("NAL extraction failed: %x, %v", nals, err)
        }
        if len(p.buf) != 0 {
            t.Fatal("parser retained completed access unit")
        }
    }
}

// The receiver must get a complete multi-slice IDR before any next encoder buffer
// is written or capture closes. This is the latency regression test.
func TestQuestAccessUnitSentWithoutNextFrame(t *testing.T) {
    sender, receiver := net.Pipe()
    defer sender.Close()
    defer receiver.Close()
    capture, writer := io.Pipe()
    defer capture.Close()
    defer writer.Close()
    ctx, cancel := context.WithCancel(context.Background())
    defer cancel()
    s := &MirrorSession{dataConn: sender, firstFrameSent: make(chan struct{}), timestampBias: 25*time.Millisecond}
    done := make(chan error, 1)
    go func() { done <- s.StreamAccessUnits(ctx, capture) }()
    data := []byte{
        0,0,0,1,0x67,0x42,0,0x1f,0xf8,0x0a,0,0xb7,0x20,
        0,0,0,1,0x68,0xce,0x3c,0x80,
        0,0,0,1,0x65,0x80,0xab,
        0,0,1,0x65,0x40,0xcd,
    }
    go func() { _, _ = writer.Write(questFrame(data)) }()
    _ = receiver.SetReadDeadline(time.Now().Add(3*time.Second))
    readPacket := func() (byte, []byte) {
        t.Helper()
        var header [128]byte
        if _, err := io.ReadFull(receiver, header[:]); err != nil {
            t.Fatalf("waiting for current frame without next AU: %v", err)
        }
        payload := make([]byte, binary.LittleEndian.Uint32(header[:4]))
        if _, err := io.ReadFull(receiver, payload); err != nil {
            t.Fatal(err)
        }
        return header[4], payload
    }
    if typ, _ := readPacket(); typ != 1 {
        t.Fatal("expected codec configuration")
    }
    typ, payload := readPacket()
    want := append(avccWrap([]byte{0x65,0x80,0xab}), avccWrap([]byte{0x65,0x40,0xcd})...)
    if typ != 0 || !bytes.Equal(payload, want) {
        t.Fatalf("current frame: type=%d payload=%x, want=%x", typ, payload, want)
    }
    cancel()
    _ = writer.Close()
    select {
    case <-done:
    case <-time.After(3*time.Second):
        t.Fatal("stream did not finish on close")
    }
}
''')

print("Quest experiment applied: 25ms target/floor, complete-frame forwarding, partial-frame handling")
