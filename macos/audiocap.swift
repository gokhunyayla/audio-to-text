// audiocap – mikrofonu ya da bilgisayarın ses çıkışını canlı yakalar.
//
// Kullanım:  audiocap mic       → mikrofon
//            audiocap system    → bilgisayarın çaldığı ses (Zoom/Teams'deki karşı taraf vb.)
//
// Çıktı: stdout'a ham PCM16, little-endian, mono, 24 kHz (OpenAI canlı transkripsiyonun beklediği biçim).
// Hata ve durum mesajları stderr'e yazılır; izin yoksa "PERMISSION_DENIED" yazıp 2 koduyla çıkar.
// stdin kapanınca ya da SIGTERM gelince durur.

import AVFoundation
import CoreMedia
import Foundation
import ScreenCaptureKit

let targetRate: Double = 24000
let output = FileHandle.standardOutput

func log(_ message: String) {
    FileHandle.standardError.write((message + "\n").data(using: .utf8)!)
}

func fail(_ message: String, code: Int32 = 1) -> Never {
    log(message)
    exit(code)
}

/// Float örnekleri PCM16'ya çevirip stdout'a yazar.
func writeSamples(_ samples: UnsafePointer<Float>, count: Int) {
    guard count > 0 else { return }
    var data = Data(count: count * 2)
    data.withUnsafeMutableBytes { raw in
        let out = raw.bindMemory(to: Int16.self)
        for i in 0..<count {
            let s = max(-1.0, min(1.0, samples[i]))
            out[i] = Int16(s * 32767).littleEndian
        }
    }
    do { try output.write(contentsOf: data) } catch { exit(0) }  // okuyan taraf kapandı
}

// MARK: - Mikrofon

final class MicCapture {
    let engine = AVAudioEngine()
    var converter: AVAudioConverter?
    let format = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: targetRate, channels: 1, interleaved: false)!

    func start() {
        switch AVCaptureDevice.authorizationStatus(for: .audio) {
        case .authorized:
            run()
        case .notDetermined:
            AVCaptureDevice.requestAccess(for: .audio) { granted in
                if !granted { fail("PERMISSION_DENIED microphone", code: 2) }
                DispatchQueue.main.async { self.run() }
            }
        default:
            fail("PERMISSION_DENIED microphone", code: 2)
        }
    }

    func run() {
        let input = engine.inputNode
        let inFormat = input.outputFormat(forBus: 0)
        guard inFormat.sampleRate > 0 else { fail("Mikrofon bulunamadı.") }
        converter = AVAudioConverter(from: inFormat, to: format)
        input.installTap(onBus: 0, bufferSize: 4096, format: inFormat) { [weak self] buffer, _ in
            self?.convert(buffer)
        }
        do { try engine.start() } catch { fail("Mikrofon başlatılamadı: \(error.localizedDescription)") }
        log("READY mic")
    }

    func convert(_ buffer: AVAudioPCMBuffer) {
        guard let converter else { return }
        let ratio = targetRate / buffer.format.sampleRate
        let capacity = AVAudioFrameCount(Double(buffer.frameLength) * ratio) + 32
        guard let out = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: capacity) else { return }
        var supplied = false
        var error: NSError?
        converter.convert(to: out, error: &error) { _, status in
            if supplied { status.pointee = .noDataNow; return nil }
            supplied = true
            status.pointee = .haveData
            return buffer
        }
        if let channel = out.floatChannelData?[0] {
            writeSamples(channel, count: Int(out.frameLength))
        }
    }
}

// MARK: - Bilgisayar sesi (ScreenCaptureKit)

final class SystemCapture: NSObject, SCStreamOutput, SCStreamDelegate {
    var stream: SCStream?
    let queue = DispatchQueue(label: "audiocap.system")

    func start() {
        SCShareableContent.getExcludingDesktopWindows(false, onScreenWindowsOnly: true) { content, error in
            guard let content, let display = content.displays.first else {
                fail("PERMISSION_DENIED system-audio \(error?.localizedDescription ?? "")", code: 2)
            }
            let filter = SCContentFilter(display: display, excludingWindows: [])
            let config = SCStreamConfiguration()
            config.capturesAudio = true
            config.excludesCurrentProcessAudio = true
            config.sampleRate = Int(targetRate)
            config.channelCount = 1
            // Görüntü gerekmiyor: en küçük boyut ve en düşük kare hızı
            config.width = 2
            config.height = 2
            config.minimumFrameInterval = CMTime(value: 1, timescale: 1)
            let stream = SCStream(filter: filter, configuration: config, delegate: self)
            do {
                try stream.addStreamOutput(self, type: .audio, sampleHandlerQueue: self.queue)
                try stream.addStreamOutput(self, type: .screen, sampleHandlerQueue: self.queue)
            } catch {
                fail("Ses yakalama hazırlanamadı: \(error.localizedDescription)")
            }
            stream.startCapture { error in
                if let error { fail("PERMISSION_DENIED system-audio \(error.localizedDescription)", code: 2) }
                log("READY system")
            }
            self.stream = stream
        }
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer sampleBuffer: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .audio, sampleBuffer.isValid else { return }
        var blockBuffer: CMBlockBuffer?
        var listSize = 0
        CMSampleBufferGetAudioBufferListWithRetainedBlockBuffer(
            sampleBuffer, bufferListSizeNeededOut: &listSize, bufferListOut: nil, bufferListSize: 0,
            blockBufferAllocator: nil, blockBufferMemoryAllocator: nil, flags: 0, blockBufferOut: nil)
        let raw = UnsafeMutableRawPointer.allocate(byteCount: listSize, alignment: MemoryLayout<AudioBufferList>.alignment)
        defer { raw.deallocate() }
        let list = raw.bindMemory(to: AudioBufferList.self, capacity: 1)
        let status = CMSampleBufferGetAudioBufferListWithRetainedBlockBuffer(
            sampleBuffer, bufferListSizeNeededOut: nil, bufferListOut: list, bufferListSize: listSize,
            blockBufferAllocator: nil, blockBufferMemoryAllocator: nil,
            flags: kCMSampleBufferFlag_AudioBufferList_Assure16ByteAlignment, blockBufferOut: &blockBuffer)
        guard status == noErr else { return }
        // Mono Float32 istendi; ilk tampon yeterli
        let buffers = UnsafeMutableAudioBufferListPointer(list)
        guard let first = buffers.first, let data = first.mData else { return }
        let count = Int(first.mDataByteSize) / MemoryLayout<Float>.size
        writeSamples(data.assumingMemoryBound(to: Float.self), count: count)
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        fail("Ses yakalama durdu: \(error.localizedDescription)")
    }
}

// MARK: - Giriş

signal(SIGPIPE, SIG_IGN)
signal(SIGTERM) { _ in exit(0) }

// stdin kapanınca (ana uygulama kapandıysa) çık
DispatchQueue.global().async {
    while FileHandle.standardInput.availableData.count > 0 {}
    exit(0)
}

let mode = CommandLine.arguments.dropFirst().first ?? ""
var keepAlive: AnyObject?
switch mode {
case "mic":
    let capture = MicCapture()
    keepAlive = capture
    capture.start()
case "system":
    let capture = SystemCapture()
    keepAlive = capture
    capture.start()
default:
    fail("Kullanım: audiocap mic|system")
}
dispatchMain()
