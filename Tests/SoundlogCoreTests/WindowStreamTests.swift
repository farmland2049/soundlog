import XCTest
@testable import SoundlogCore

#if canImport(zlib)
final class WindowStreamTests: XCTestCase {
    func testRejectsRawAndCompressedLinksBeforeReading() throws {
        let fm = FileManager.default
        let folder = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try fm.createDirectory(at: folder, withIntermediateDirectories: true)
        defer { try? fm.removeItem(at: folder) }
        let file = folder.appendingPathComponent("sound-event-windows.ndjson")
        let target = folder.appendingPathComponent("held")
        for link in [file, file.appendingPathExtension("gz")] {
            try fm.createSymbolicLink(at: link, withDestinationURL: target)
            XCTAssertThrowsError(try WindowStream.validatePaths(file))
            try Data("sample".utf8).write(to: target)
            XCTAssertThrowsError(try WindowStream.read(file) { _ in XCTFail("followed link") })
            XCTAssertThrowsError(try UnifiedOutput.buildManifest(inputPath: "sample.wav", sourceSHA256: "hash",
                duration: nil, coverageRanges: [], modules: [:], samples: [:],
                artifactURLs: ["sound-event-windows": file], baseDirectory: folder))
            try fm.removeItem(at: link)
            try fm.removeItem(at: target)
        }
    }

    func testGzipValidationReadResumeAndLogicalManifest() throws {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: folder) }
        let file = folder.appendingPathComponent("sound-event-windows.ndjson")
        let gzip = file.appendingPathExtension("gz")
        let summary = folder.appendingPathComponent("sound-events.json")
        let manifest = folder.appendingPathComponent("run-manifest.json")
        let sha = "58a5d9fa1ee1a2231f89ffad317693f27bcbb5e7079226846fde5954ff0c3b3a"
        // 800 synthetic windows, spanning more than one 64 KiB read.
        let data = try XCTUnwrap(Data(base64Encoded: "H4sIAAAAAAAC/+3MoQ7CMABFUc9nVE+A5ScQkwTRrF3SjHQJ7YJY+Hemkegj73vJ2UPr8dVv89xyH/O01tTC9TyEXNPPeBnCFGsqKfZ85P1x9DO2VuYyxV7WOvbYt+MJW13q+q7hc9rxeDwej8fj8Xg8Ho/H4/F4PB6Px+PxeDwej8fj8Xg8Ho/H4/F4PB6Px+PxeDwej8fj8Xg8Ho/H4/F4PB6Px+PxeDwej8fj8Xg8Ho/H4/F4PB6Px+PxeDwej8fj8Xg8Ho/H4/F4PB6Px+PxeDwej8fj8Xg8Ho/H4/F4PB6Px+PxeDwej8fj8Xg8Ho/H4/F4PB6Px+PxeDwej8fj8Xg8Ho/H4/F4PB6Px+PxeDwej8fj8Xg8Ho/H4/F4PB6Px+PxeDwej8fj8Xg8Ho/H4/F4PB6Px+PxeDwej8fj8Xg8Ho/H4/F4PB6Px+PxeDwej8fj8Xg8Ho/H4/F4PB6Px+PxeDwej/+H/wI++9AC4CgBAA=="))
        try data.write(to: gzip)
        try Data(#"{"schemaVersion":1,"sourceSHA256":"hash","engine":"engine","parameters":{},"windowCount":800}"#.utf8).write(to: summary)
        func save(_ digest: String) throws {
            let fields = ["artifacts":["sound-event-windows":["path":file.lastPathComponent,"sha256":digest]]]
            try JSONSerialization.data(withJSONObject: fields).write(to: manifest)
        }
        try save(sha)
        let fp = ResumeFingerprint(sourceSHA256:"hash",engine:"engine",parameters:[:])
        let completed = IntegratedModuleStatus(state:"completed",fingerprint:fp)
        XCTAssertEqual(IntegratedModuleResumePlanner.plan(expected:fp,status:completed,artifactURL:summary,sidecarURL:file), .reuse)
        let rows = try SoundEventWindowReader.windows(at:[0,399,799],from:file)
        XCTAssertEqual(rows.count,3)
        XCTAssertEqual(rows[799]?.classificationStatus,"unknown")
        let rebuilt = try UnifiedOutput.buildManifest(inputPath:"sample.wav", sourceSHA256:"hash", duration:nil,
            coverageRanges:[],modules:[:],samples:[:],artifactURLs:["sound-event-windows":file],baseDirectory:folder)
        XCTAssertEqual(rebuilt.artifacts["sound-event-windows"]?.sha256,sha)
        XCTAssertEqual(rebuilt.artifacts["sound-event-windows"]?.path,file.lastPathComponent)
        try save(String(repeating:"0", count:64))
        XCTAssertThrowsError(try SoundEventWindowReader.windows(at:[0],from:file))
        try save(sha)
        try data.dropLast(6).write(to:gzip)
        XCTAssertThrowsError(try SoundEventSidecarValidator.validate(summaryURL:summary,sidecarURL:file))
        XCTAssertThrowsError(try SoundEventWindowReader.windows(at:[0],from:file))
    }
}
#endif
