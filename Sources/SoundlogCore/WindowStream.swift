import Foundation
#if canImport(Darwin)
import Darwin
#elseif canImport(Glibc)
import Glibc
#endif
#if canImport(zlib)
import zlib
#endif
#if canImport(CryptoKit)
import CryptoKit
#endif

/// Logical NDJSON names and hashes stay stable when only a gzip copy is present.
public enum WindowStream {
    // Check before resume planning as well. Invalid sidecars must not trigger a rerun over a link.
    public static func validatePaths(_ url: URL) throws {
        for candidate in [url, url.appendingPathExtension("gz")] {
            var info = stat()
            if lstat(candidate.path, &info) != 0 {
                if errno == ENOENT { continue }
                throw TranscriptionError.io("无法检查声学明细路径")
            }
            guard (info.st_mode & S_IFMT) == S_IFREG else {
                throw TranscriptionError.io("声学明细必须是普通文件，不能使用链接")
            }
        }
    }

    public static func exists(_ url: URL) -> Bool {
        FileManager.default.fileExists(atPath: url.path) ||
        FileManager.default.fileExists(atPath: url.appendingPathExtension("gz").path)
    }

    /// Returns the original content digest for a compressed stream.
    @discardableResult
    static func read(_ url: URL, consume: (Data) throws -> Void) throws -> String? {
        try validatePaths(url)
        if FileManager.default.fileExists(atPath: url.path) {
            let fd = open(url.path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC)
            guard fd >= 0 else { throw TranscriptionError.io("无法打开原始声学明细") }
            let file = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
            defer { try? file.close() }
            while let block = try file.read(upToCount: 65536), !block.isEmpty {
                try consume(block)
            }
            return nil
        }
        #if canImport(zlib)
        let compressed = url.appendingPathExtension("gz")
        let manifest = url.deletingLastPathComponent().appendingPathComponent("run-manifest.json")
        struct Records: Decodable { let artifacts: [String: ArtifactRecord] }
        let records = try JSONDecoder().decode(Records.self, from: Data(contentsOf: manifest))
        guard let record = records.artifacts["sound-event-windows"], record.path == url.lastPathComponent else {
            throw TranscriptionError.io("声学明细原始校验记录不可用")
        }
        let fd = open(compressed.path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC)
        guard fd >= 0 else { throw TranscriptionError.io("无法打开压缩声学明细") }
        guard let stream = gzdopen(fd, "rb") else {
            close(fd)
            throw TranscriptionError.io("压缩声学明细不可用")
        }
        defer { gzclose(stream) }
        guard gzdirect(stream) == 0 else { throw TranscriptionError.io("声学明细不是 gzip 格式") }
        #if canImport(CryptoKit)
        var hash = CryptoKit.SHA256()
        #else
        var hash = SHA256.Hasher()
        #endif
        var bytes = [UInt8](repeating: 0, count: 65536)
        while true {
            let n = gzread(stream, &bytes, 65536)
            guard n > 0 else {
                var code: Int32 = 0
                _ = gzerror(stream, &code)
                guard n == 0, code == Z_OK, gzeof(stream) != 0 else {
                    throw TranscriptionError.io("压缩声学明细损坏或未写完")
                }
                break
            }
            let chunk = Data(bytes.prefix(Int(n)))
            #if canImport(CryptoKit)
            hash.update(data: chunk)
            #else
            hash.update(chunk)
            #endif
            try consume(chunk)
        }
        #if canImport(CryptoKit)
        let result = hash.finalize().map { String(format: "%02x", $0) }.joined()
        #else
        let result = hash.finalize()
        #endif
        guard result == record.sha256 else { throw TranscriptionError.io("解压后的声学明细校验失败") }
        return result
        #else
        throw TranscriptionError.io("声学明细缺失或系统不支持 gzip")
        #endif
    }
}
