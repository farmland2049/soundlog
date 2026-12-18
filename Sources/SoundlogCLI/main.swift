import Foundation
import SoundlogCore

@main struct SoundlogCLI {
    private static func logError(_ message: String) {
        FileHandle.standardError.write(Data((message + "\n").utf8))
    }

    static func main() async {
        let arguments = Array(CommandLine.arguments.dropFirst())
        if arguments == ["speaker-models", "install"] {
            #if os(macOS)
            do {
                let receipt = try await FluidAudioSpeakerEngine.installAndValidateModels()
                let encoder = JSONEncoder(); encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
                print(String(decoding: try encoder.encode(receipt), as: UTF8.self))
                return
            } catch {
                FileHandle.standardError.write(Data("说话人模型安装或校验失败: \(error)\n".utf8)); exit(1)
            }
            #else
            FileHandle.standardError.write(Data("错误: FluidAudio 说话人模型仅支持 macOS。\n".utf8)); exit(2)
            #endif
        }
        do {
            let options = try CLIOptions.parse(arguments)
            let processStart = Date()
            let files = try InputEnumerator.files(at: options.input)
            let run = options.runDirectory ?? options.outputRoot.appendingPathComponent("run-\(ISO8601DateFormatter().string(from: Date()).replacingOccurrences(of: ":", with: "-") )-\(UUID().uuidString.prefix(8))", isDirectory: true)
            try FileManager.default.createDirectory(at: run, withIntermediateDirectories: true)
            let manifest = try InputEnumerator.manifest(at: options.input)
            let encoder = JSONEncoder(); encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
            try AtomicFile.write(try encoder.encode(manifest), to: run.appendingPathComponent("manifest.json"))
            if options.command == .manifest { print("清单已写入: \(run.path)"); return }
            if options.command == .process {
                let allowed = Set(["locale", "confidenceThreshold", "minimumEventDurationSeconds", "mergeGapSeconds", "engines", "mock", "identityLibrary", "identityThreshold"])
                if let unknown = options.parameters.keys.first(where: { !allowed.contains($0) }) {
                    throw TranscriptionError.usage("process 不支持参数: \(unknown)")
                }
                let isMock = SoundlogMockConfiguration.isMockEnabled(parameters: options.parameters)
                let nonSoundParams = Set(["locale", "engines", "mock", "identityLibrary", "identityThreshold"])
                let diarizationParameters = try SoundEventParameterParser.parse(options.parameters.filter { !nonSoundParams.contains($0.key) })
                let identityLibraryPath = options.parameters["identityLibrary"]
                let identityThreshold: Double = options.parameters["identityThreshold"].flatMap { Double($0) } ?? 0.8
                guard identityThreshold.isFinite, (0...1).contains(identityThreshold) else {
                    throw TranscriptionError.usage("identityThreshold 必须是 0 到 1 之间的数字")
                }
                let identityLibrary: IdentityLibrary?
                if let path = identityLibraryPath {
                    let libURL = URL(fileURLWithPath: path)
                    if FileManager.default.fileExists(atPath: libURL.path) {
                        do {
                            identityLibrary = try IdentityLibrary.load(from: libURL)
                        } catch {
                            throw TranscriptionError.io("无法加载身份库: \(error)")
                        }
                    } else {
                        identityLibrary = IdentityLibrary()
                    }
                } else {
                    identityLibrary = nil
                }
                var anyFailed = false
                var fileRecords: [BatchAcceptanceReport.FileRecord] = []
                for file in files {
                    do {
                        let hash: String
                        do {
                            hash = try SHA256.file(file)
                        } catch {
                            anyFailed = true
                            let reason = "文件读取或计算哈希失败: \(error)"
                            fileRecords.append(BatchAcceptanceReport.FileRecord(path: file.path, status: "failed", failureReason: reason, modules: ["inputValidation": "failed"]))
                            logError("处理 \(file.lastPathComponent) 失败: \(reason)")
                            continue
                        }
                        let safeName = file.lastPathComponent.replacingOccurrences(of: "/", with: "_")
                        let output = run.appendingPathComponent("\(hash.prefix(16))-\(safeName)", isDirectory: true)
                        do {
                            try FileManager.default.createDirectory(at: output, withIntermediateDirectories: true)
                        } catch {
                            anyFailed = true
                            let reason = "产物目录创建失败: \(error)"
                            fileRecords.append(BatchAcceptanceReport.FileRecord(path: file.path, status: "failed", failureReason: reason, modules: ["outputDirectory": "failed"]))
                            logError("处理 \(file.lastPathComponent) 失败: \(reason)")
                            continue
                        }
                        let soundWindowsArtifact = output.appendingPathComponent("sound-event-windows.ndjson")
                        try WindowStream.validatePaths(soundWindowsArtifact)
                        let statusURL = output.appendingPathComponent("processing-status.json")
                        var status = (try? JSONDecoder().decode(IntegratedProcessingStatus.self, from: Data(contentsOf: statusURL)))
                            .flatMap { $0.sourceSHA256 == hash ? $0 : nil }
                            ?? IntegratedProcessingStatus(sourcePath: file.path, sourceSHA256: hash)
                        func record(_ module: String, _ state: String, _ error: String? = nil, _ fingerprint: ResumeFingerprint? = nil) throws {
                            status.record(module, state: state, error: error, fingerprint: fingerprint)
                            try IntegratedArtifactValidator.validate(status: status)
                            try AtomicFile.write(try encoder.encode(status), to: statusURL)
                        }
                        let locale = options.parameters["locale"] ?? "zh-CN"
                        let transcriptionEngineName = isMock ? "apple-speech-analyzer-mock" : "apple-speech-analyzer"
                        let transcriptionFingerprint = ResumeFingerprint(sourceSHA256: hash, engine: transcriptionEngineName, parameters: ["locale": locale])
                        let rawArtifact = output.appendingPathComponent("raw.json")
                        let transcriptionCompleted: Bool
                        if isMock {
                            let mockEngine = MockTranscriptionEngine(localeIdentifier: locale)
                            transcriptionCompleted = await IntegratedModuleExecutor.execute(module: "transcription", fingerprint: transcriptionFingerprint, artifactURL: rawArtifact, status: &status, statusURL: statusURL, encoder: encoder) {
                                let outcomes = await TranscriptionRun(engine: mockEngine).process(files: [file], runDirectory: run, parameters: ["locale": locale], forceRerun: true, writeMarkdown: false)
                                guard let result = outcomes.first, !result.failed else { throw TranscriptionError.io("Mock 转写管线失败；详情请查看同目录 status.json") }
                            }
                        } else {
                            #if canImport(Speech) && canImport(AVFoundation)
                            transcriptionCompleted = await IntegratedModuleExecutor.execute(module: "transcription", fingerprint: transcriptionFingerprint, artifactURL: rawArtifact, status: &status, statusURL: statusURL, encoder: encoder) {
                                if #available(macOS 26.0, *) {
                                    let engine = AppleSpeechEngine(localeIdentifier: locale)
                                    let outcomes = await TranscriptionRun(engine: engine).process(files: [file], runDirectory: run, parameters: ["locale": locale], forceRerun: true, writeMarkdown: false)
                                    guard let result = outcomes.first, !result.failed else { throw TranscriptionError.io("转写管线失败；详情请查看同目录 status.json") }
                                } else { throw TranscriptionError.io("需要 macOS 26 或更高版本") }
                            }
                            #else
                            IntegratedModuleExecutor.skip(module: "transcription", state: "unsupported", reason: "Speech/AVFoundation 不可用", fingerprint: transcriptionFingerprint, status: &status, statusURL: statusURL, encoder: encoder)
                            transcriptionCompleted = false
                            #endif
                        }
                        if !transcriptionCompleted { anyFailed = true }

                        let soundEngineName = isMock ? "apple-sound-analysis-mock" : "apple-sound-analysis-version1"
                        let soundFingerprint = ResumeFingerprint(sourceSHA256: hash, engine: soundEngineName, parameters: ["confidenceThreshold": String(diarizationParameters.confidenceThreshold), "minimumEventDurationSeconds": String(diarizationParameters.minimumEventDurationSeconds), "mergeGapSeconds": String(diarizationParameters.mergeGapSeconds)])
                        let soundArtifact = output.appendingPathComponent("sound-events.json")
                        let soundCompleted: Bool
                        if isMock {
                            let mockEngine = MockSoundEventEngine()
                            soundCompleted = await IntegratedModuleExecutor.execute(module: "soundEvents", fingerprint: soundFingerprint, artifactURL: soundArtifact, sidecarURL: soundWindowsArtifact, status: &status, statusURL: statusURL, encoder: encoder) {
                                _ = try await SoundEventPipeline(engine: mockEngine).run(file: file, runDirectory: output, parameters: diarizationParameters)
                            }
                        } else {
                            #if canImport(SoundAnalysis) && canImport(AVFoundation)
                            // Legacy runs embedded candidates in the summary and have no sidecar.
                            // They are intentionally recomputed once into the new two-file format.
                            soundCompleted = await IntegratedModuleExecutor.execute(module: "soundEvents", fingerprint: soundFingerprint, artifactURL: soundArtifact, sidecarURL: soundWindowsArtifact, status: &status, statusURL: statusURL, encoder: encoder) {
                                _ = try await SoundEventPipeline(engine: AppleSoundEventEngine()).run(file: file, runDirectory: output, parameters: diarizationParameters)
                            }
                            #else
                            IntegratedModuleExecutor.skip(module: "soundEvents", state: "unsupported", reason: "SoundAnalysis/AVFoundation 不可用", fingerprint: soundFingerprint, status: &status, statusURL: statusURL, encoder: encoder)
                            soundCompleted = false
                            #endif
                        }
                        if !soundCompleted { anyFailed = true }

                        let speakerEngineName = isMock ? "FluidAudio.OfflineVBx-mock@0.17.7" : "FluidAudio.OfflineVBx@0.17.7"
                        let speakerFingerprint = ResumeFingerprint(sourceSHA256: hash, engine: speakerEngineName, parameters: [:])
                        let speakerArtifact = output.appendingPathComponent("speaker-timeline.json")
                        let speakerCompleted: Bool
                        if isMock {
                            let mockEngine = MockSpeakerDiarizationEngine()
                            speakerCompleted = await IntegratedModuleExecutor.execute(module: "speakerDiarization", fingerprint: speakerFingerprint, artifactURL: speakerArtifact, status: &status, statusURL: statusURL, encoder: encoder) {
                                _ = try await SpeakerTimelinePipeline(engine: mockEngine).run(file: file, runDirectory: output)
                            }
                        } else {
                            #if os(macOS)
                            speakerCompleted = await IntegratedModuleExecutor.execute(module: "speakerDiarization", fingerprint: speakerFingerprint, artifactURL: speakerArtifact, status: &status, statusURL: statusURL, encoder: encoder) {
                                _ = try await SpeakerTimelinePipeline(engine: FluidAudioSpeakerEngine()).run(file: file, runDirectory: output)
                            }
                            #else
                            IntegratedModuleExecutor.skip(module: "speakerDiarization", state: "unsupported", reason: "FluidAudio 仅支持 macOS", fingerprint: speakerFingerprint, status: &status, statusURL: statusURL, encoder: encoder)
                            speakerCompleted = false
                            #endif
                        }
                        if !speakerCompleted { anyFailed = true }

                        let alignmentFingerprint = ResumeFingerprint(sourceSHA256: hash, engine: "temporal_overlap_candidates", parameters: ["transcription": locale, "diarization": speakerFingerprint.engine])
                        let alignmentArtifact = output.appendingPathComponent("speaker-aligned-transcript.json")
                        if status.modules["transcription"]?.state == "completed", status.modules["speakerDiarization"]?.state == "completed" {
                            let alignmentCompleted = await IntegratedModuleExecutor.execute(module: "speakerAlignment", fingerprint: alignmentFingerprint, artifactURL: alignmentArtifact, status: &status, statusURL: statusURL, encoder: encoder) {
                                _ = try SpeakerTranscriptAlignmentPipeline().run(file: file, runDirectory: output, writeMarkdown: false)
                            }
                            if !alignmentCompleted { anyFailed = true }
                        } else {
                            IntegratedModuleExecutor.skip(module: "speakerAlignment", reason: "转写或说话人分离未完成", fingerprint: alignmentFingerprint, status: &status, statusURL: statusURL, encoder: encoder)
                        }

                        let identityEngineName = isMock ? "FluidAudio.Embedding-mock@0.17.7" : "FluidAudio.Embedding@0.17.7"
                        let identityFingerprint = ResumeFingerprint(
                            sourceSHA256: hash,
                            engine: identityEngineName,
                            parameters: [
                                "identityLibrary": identityLibraryPath ?? "",
                                "identityThreshold": String(identityThreshold)
                            ]
                        )
                        let identityArtifact = output.appendingPathComponent("speaker-identities.json")
                        if let lib = identityLibrary {
                            if status.modules["speakerDiarization"]?.state == "completed",
                               let timelineData = try? Data(contentsOf: output.appendingPathComponent("speaker-timeline.json")),
                               let timelineDoc = try? JSONDecoder().decode(SpeakerTimelineDocument.self, from: timelineData) {
                                let identityCompleted: Bool
                                if isMock {
                                    let extractor = MockSpeakerEmbeddingExtractor()
                                    identityCompleted = await IntegratedModuleExecutor.execute(
                                        module: "speakerIdentities",
                                        fingerprint: identityFingerprint,
                                        artifactURL: identityArtifact,
                                        status: &status,
                                        statusURL: statusURL,
                                        encoder: encoder
                                    ) {
                                        _ = try await SpeakerIdentityPipeline(
                                            extractor: extractor,
                                            identityLibrary: lib,
                                            threshold: identityThreshold
                                        ).run(file: file, timeline: timelineDoc, runDirectory: output)
                                    }
                                } else {
                                    #if os(macOS) && canImport(FluidAudio)
                                    let extractor = FluidAudioSpeakerEmbeddingExtractor()
                                    identityCompleted = await IntegratedModuleExecutor.execute(
                                        module: "speakerIdentities",
                                        fingerprint: identityFingerprint,
                                        artifactURL: identityArtifact,
                                        status: &status,
                                        statusURL: statusURL,
                                        encoder: encoder
                                    ) {
                                        _ = try await SpeakerIdentityPipeline(
                                            extractor: extractor,
                                            identityLibrary: lib,
                                            threshold: identityThreshold
                                        ).run(file: file, timeline: timelineDoc, runDirectory: output)
                                    }
                                    #else
                                    IntegratedModuleExecutor.skip(
                                        module: "speakerIdentities",
                                        state: "unsupported",
                                        reason: "FluidAudio 声纹提取仅支持 macOS",
                                        fingerprint: identityFingerprint,
                                        status: &status,
                                        statusURL: statusURL,
                                        encoder: encoder
                                    )
                                    identityCompleted = false
                                    #endif
                                }
                                if !identityCompleted { anyFailed = true }
                            } else {
                                IntegratedModuleExecutor.skip(
                                    module: "speakerIdentities",
                                    reason: "说话人时间线未就绪",
                                    fingerprint: identityFingerprint,
                                    status: &status,
                                    statusURL: statusURL,
                                    encoder: encoder
                                )
                            }
                        } else {
                            IntegratedModuleExecutor.skip(
                                module: "speakerIdentities",
                                state: "skipped",
                                reason: "未提供 identityLibrary 参数",
                                fingerprint: identityFingerprint,
                                status: &status,
                                statusURL: statusURL,
                                encoder: encoder
                            )
                        }
                        // Render one user-facing transcript and a hash-indexed run manifest from
                        // whatever modules completed. A module failure never suppresses these.
                        var artifactURLs: [String: URL] = [:]
                        let candidatesURL = output.appendingPathComponent("speaker-aligned-transcript.json")
                        if let data = try? Data(contentsOf: candidatesURL),
                           let document = try? JSONDecoder().decode(SpeakerAlignedTranscriptDocument.self, from: data) {
                            let url = output.appendingPathComponent("speaker-aligned-transcript.md")
                            do {
                                let fingerprint = ResumeFingerprint(sourceSHA256: hash, engine: "unified-candidate-renderer-v1", parameters: ["format": "md"])
                                try UnifiedOutput.writeTranscript(document, format: "md", to: url, status: &status, statusURL: statusURL, fingerprint: fingerprint, encoder: encoder)
                                artifactURLs["speaker-aligned-transcript.md"] = url
                            } catch { anyFailed = true }
                        } else {
                            try? record("unifiedTranscript", "skipped", "没有可用候选对齐结果")
                            status.modules["unifiedTranscript"]?.execution = "skip"
                            status.modules["unifiedTranscript"]?.wallClockSeconds = 0
                            try? AtomicFile.write(try encoder.encode(status), to: statusURL)
                        }
                        let durationInfo = (try? UnifiedOutput.audioDuration(file: file)) ?? AudioDuration(seconds: nil, method: "failed", error: "无法读取输入")
                        let duration = durationInfo.seconds
                        var ranges: [AudioTimeRange] = []
                        if let rawData = try? Data(contentsOf: output.appendingPathComponent("raw.json")), let raw = try? JSONDecoder().decode(RawTranscription.self, from: rawData) {
                            ranges += raw.coverage.compactMap { try? AudioTimeRange(startOffsetSeconds: $0.start, endOffsetSeconds: $0.end) }
                            artifactURLs["transcription-raw"] = output.appendingPathComponent("raw.json")
                        }
                        for name in ["sound-events.json", "speaker-timeline.json", "speaker-aligned-transcript.json", "speaker-identities.json"] {
                            let url = output.appendingPathComponent(name)
                            if FileManager.default.fileExists(atPath: url.path) { artifactURLs[name] = url }
                        }
                        if WindowStream.exists(soundWindowsArtifact) { artifactURLs["sound-event-windows"] = soundWindowsArtifact }
                        let transcriptionStatusURL = output.appendingPathComponent("status.json")
                        if FileManager.default.fileExists(atPath: transcriptionStatusURL.path) {
                            artifactURLs["status.json"] = transcriptionStatusURL
                        }
                        let coverageStarted = Date()
                        if let duration, let _ = try? UnifiedOutput.coverageReport(ranges: ranges, duration: duration) {
                            try? record("inputCoverage", "completed")
                            status.modules["inputCoverage"]?.execution = "recomputed"
                            status.modules["inputCoverage"]?.wallClockSeconds = Date().timeIntervalSince(coverageStarted)
                            try? AtomicFile.write(try encoder.encode(status), to: statusURL)
                        } else if duration != nil {
                            try? record("inputCoverage", "incomplete", "处理范围超出音频时长或范围无效")
                            status.modules["inputCoverage"]?.execution = "recomputed"
                            status.modules["inputCoverage"]?.wallClockSeconds = Date().timeIntervalSince(coverageStarted)
                            try? AtomicFile.write(try encoder.encode(status), to: statusURL)
                        } else {
                            try? record("inputCoverage", "failed", "无法解析音频时长以计算覆盖")
                            status.modules["inputCoverage"]?.execution = "recomputed"
                            status.modules["inputCoverage"]?.wallClockSeconds = Date().timeIntervalSince(coverageStarted)
                            try? AtomicFile.write(try encoder.encode(status), to: statusURL)
                        }
                        var sampleMap = Dictionary(uniqueKeysWithValues: artifactURLs.compactMap { key, url -> (String, [String])? in
                            guard key != "sound-event-windows" else { return nil }
                            guard let data = try? Data(contentsOf: url) else { return nil }
                            if key == "transcription-raw", let raw = try? JSONDecoder().decode(RawTranscription.self, from: data) {
                                return (key, raw.segments.map { "\($0.startOffsetSeconds)-\($0.endOffsetSeconds): \($0.text)" })
                            }
                            if key == "speaker-timeline.json", let doc = try? JSONDecoder().decode(SpeakerTimelineDocument.self, from: data) {
                                return (key, doc.segments.map { segment in
                                    let label = segment.speakerID ?? "未匹配"
                                    return "\(segment.startOffsetSeconds)-\(segment.endOffsetSeconds): \(label)"
                                })
                            }
                            if key == "speaker-aligned-transcript.json", let doc = try? JSONDecoder().decode(SpeakerAlignedTranscriptDocument.self, from: data) {
                                return (key, doc.segments.map { segment in
                                    let labels = UnifiedOutput.candidateLabels(segment)
                                    let candidates = labels.isEmpty ? "未匹配" : labels.joined(separator: "、")
                                    return "\(segment.absoluteStartLocal): [\(candidates)] \(segment.text)"
                                })
                            }
                            if key == "sound-events.json", let doc = try? JSONDecoder().decode(SoundEventsDocument.self, from: data) {
                                return (key, doc.events.map { "\($0.startOffsetSeconds)-\($0.endOffsetSeconds): \($0.category)" })
                            }
                            if key == "speaker-identities.json", let doc = try? JSONDecoder().decode(SpeakerIdentitiesDocument.self, from: data) {
                                return (key, doc.assignments.map { "\($0.speakerID): \($0.displayName ?? "未知")" })
                            }
                            return nil
                        })
                        let soundSummaryURL = output.appendingPathComponent("sound-events.json")
                        let soundWindowsURL = output.appendingPathComponent("sound-event-windows.ndjson")
                        if let data = try? Data(contentsOf: soundSummaryURL),
                           let summary = try? JSONDecoder().decode(SoundEventsDocument.self, from: data), summary.windowCount > 0,
                           WindowStream.exists(soundWindowsURL) {
                            let n = min(3, summary.windowCount), middleStart = max(0, (summary.windowCount - n) / 2)
                            let indices = Set(Array(0..<n) + Array(middleStart..<(middleStart + n)) + Array((summary.windowCount - n)..<summary.windowCount))
                            if let windows = try? SoundEventWindowReader.windows(at: indices, from: soundWindowsURL) {
                                sampleMap["sound-event-window-samples"] = indices.sorted().compactMap { index in
                                    guard let window = windows[index] else { return nil }
                                    let candidates = window.candidates.map { "\($0.category)=\($0.confidence)" }.joined(separator: ",")
                                    return "\(index):\(window.startOffsetSeconds)-\(window.endOffsetSeconds):\(candidates)"
                                }
                            }
                        }
                        do {
                            for url in artifactURLs.values where url.lastPathComponent != "processing-status.json" {
                                if url == soundWindowsArtifact && !FileManager.default.fileExists(atPath: url.path) {
                                    // Only the logical NDJSON hash belongs in the manifest. No raw inode remains to cache.
                                    status.artifactFingerprints.removeValue(forKey: url.path)
                                    continue
                                }
                                status.artifactFingerprints[url.path] = try ArtifactMetadata.fingerprint(url, cached: status.artifactFingerprints[url.path])
                            }
                            try AtomicFile.write(try encoder.encode(status), to: statusURL)
                            let memory = ProcessPeakMemory.current()
                            status.record("runManifest", state: "completed", fingerprint: ResumeFingerprint(sourceSHA256: hash, engine: "run-manifest-v1", parameters: [:]))
                            status.modules["runManifest"]?.execution = "recomputed"
                            status.modules["runManifest"]?.wallClockSeconds = Date().timeIntervalSince(processStart)
                            let performance = RunPerformance(wallClockSeconds: Date().timeIntervalSince(processStart), peakMemoryBytes: memory.bytes, peakMemorySource: memory.source, ruMaxRSSUnit: memory.unit, wallClockExcludesManifestWrite: true)
                            let manifestURL = output.appendingPathComponent("run-manifest.json")
                            try UnifiedOutput.writeManifest(inputPath: file.path, sourceSHA256: hash, duration: duration, coverageRanges: ranges, modules: status.modules, samples: sampleMap, artifactURLs: artifactURLs, baseDirectory: output, to: manifestURL, cachedFingerprints: status.artifactFingerprints, encoder: encoder, durationMethod: durationInfo.method, durationError: durationInfo.error, performance: performance)
                            status.runWallClockSecondsIncludingManifestWrite = Date().timeIntervalSince(processStart)
                            try AtomicFile.write(try encoder.encode(status), to: statusURL)
                        } catch {
                            anyFailed = true
                            try? record("runManifest", "failed", String(describing: error), ResumeFingerprint(sourceSHA256: hash, engine: "run-manifest-v1", parameters: [:]))
                        }

                        let evaluation = BatchAcceptanceReport.evaluateFileStatus(modules: status.modules)
                        if evaluation.status != "completed" {
                            anyFailed = true
                        }
                        fileRecords.append(BatchAcceptanceReport.FileRecord(
                            path: file.path,
                            status: evaluation.status,
                            failureReason: evaluation.failureReason,
                            modules: evaluation.moduleStates
                        ))
                        print("三类分析结束: \(output.path)")
                    } catch {
                        anyFailed = true
                        let reason = "文件处理未知异常: \(error)"
                        fileRecords.append(BatchAcceptanceReport.FileRecord(
                            path: file.path,
                            status: "failed",
                            failureReason: reason,
                            modules: ["unhandledException": "failed"]
                        ))
                        logError("处理 \(file.lastPathComponent) 出现异常: \(reason)")
                    }
                }
                let successCount = fileRecords.filter { $0.status == "completed" }.count
                let failureCount = fileRecords.count - successCount
                let acceptanceReport = BatchAcceptanceReport(
                    runTime: ISO8601DateFormatter().string(from: processStart),
                    inputPath: options.input.path,
                    isMock: isMock,
                    totalFiles: fileRecords.count,
                    successCount: successCount,
                    failureCount: failureCount,
                    files: fileRecords
                )
                let acceptanceDir = run.appendingPathComponent("记录", isDirectory: true)
                try? FileManager.default.createDirectory(at: acceptanceDir, withIntermediateDirectories: true)
                let acceptanceURL = acceptanceDir.appendingPathComponent("整理验收.json")
                try? AtomicFile.write(try encoder.encode(acceptanceReport), to: acceptanceURL)
                print("整理验收记录已写入: \(acceptanceURL.path)")
                if anyFailed || failureCount > 0 { exit(1) }
                return
            }
            if options.command == .speakerDiarize {
                let isMock = SoundlogMockConfiguration.isMockEnabled(parameters: options.parameters)
                let engine: any SpeakerDiarizationEngine
                if isMock {
                    engine = MockSpeakerDiarizationEngine()
                } else {
                    #if os(macOS)
                    engine = FluidAudioSpeakerEngine()
                    #else
                    FileHandle.standardError.write(Data("错误: FluidAudio 说话人分离仅支持 macOS。\n".utf8)); exit(2)
                    #endif
                }
                var failed = false
                for file in files {
                    do {
                        let hash = try SHA256.file(file)
                        let output = run.appendingPathComponent("\(hash.prefix(16))-\(file.lastPathComponent)", isDirectory: true)
                        try FileManager.default.createDirectory(at: output, withIntermediateDirectories: true)
                        _ = try await SpeakerTimelinePipeline(engine: engine).run(file: file, runDirectory: output)
                        print("匿名说话人时间线已写入: \(output.path)")
                    } catch {
                        failed = true
                        logError("说话人分离 \(file.lastPathComponent) 失败: \(error)")
                    }
                }
                if failed { exit(1) }
                return
            }
            if options.command == .soundEvents {
                let isMock = SoundlogMockConfiguration.isMockEnabled(parameters: options.parameters)
                let parameters = try SoundEventParameterParser.parse(options.parameters.filter { $0.key != "engines" && $0.key != "mock" })
                let engine: any SoundEventEngine
                if isMock {
                    engine = MockSoundEventEngine()
                } else {
                    #if canImport(SoundAnalysis) && canImport(AVFoundation)
                    engine = AppleSoundEventEngine()
                    #else
                    FileHandle.standardError.write(Data("错误: 本平台不支持 SoundAnalysis 声音分类。\n".utf8)); exit(2)
                    #endif
                }
                var failed = false
                for file in files {
                    do {
                        let hash = try SHA256.file(file)
                        let output = run.appendingPathComponent("\(hash.prefix(16))-\(file.lastPathComponent)", isDirectory: true)
                        try FileManager.default.createDirectory(at: output, withIntermediateDirectories: true)
                        _ = try await SoundEventPipeline(engine: engine).run(file: file, runDirectory: output, parameters: parameters)
                        print("声音事件已写入: \(output.path)")
                    } catch {
                        failed = true
                        logError("声音事件处理 \(file.lastPathComponent) 失败: \(error)")
                    }
                }
                if failed { exit(1) }
                return
            }
            let isMock = SoundlogMockConfiguration.isMockEnabled(parameters: options.parameters)
            if isMock {
                let engine = MockTranscriptionEngine(localeIdentifier: options.parameters["locale"] ?? "zh-CN")
                let outcomes = await TranscriptionRun(engine: engine).process(files: files, runDirectory: run, parameters: options.parameters)
                for outcome in outcomes { if case .rerun(let reason) = outcome.decision, reason != "无记录" { logError("转写处理 \(outcome.file.lastPathComponent): \(reason)") } }
                if TranscriptionExitStatus.exitCode(for: outcomes) != 0 { exit(1) }
                return
            }
            #if canImport(Speech) && canImport(AVFoundation)
            if #available(macOS 26.0, *) {
                let engine = AppleSpeechEngine(localeIdentifier: options.parameters["locale"] ?? "zh-CN")
                let outcomes = await TranscriptionRun(engine: engine).process(files: files, runDirectory: run, parameters: options.parameters)
                for outcome in outcomes { if case .rerun(let reason) = outcome.decision, reason != "无记录" { logError("转写处理 \(outcome.file.lastPathComponent): \(reason)") } }
                if TranscriptionExitStatus.exitCode(for: outcomes) != 0 { exit(1) }
            } else {
                throw TranscriptionError.unsupportedPlatform
            }
            #else
            _ = files
            FileHandle.standardError.write(Data("错误: 本平台不支持苹果转写（Speech/AVFoundation 不可用）。清单已写入: \(run.path)\n".utf8))
            exit(2)
            #endif
        } catch {
            FileHandle.standardError.write(Data("错误: \(error)\n".utf8)); exit(2)
        }
    }
}

