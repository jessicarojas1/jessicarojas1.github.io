import Foundation
#if canImport(CoreGraphics)
import CoreGraphics  // CGPoint/CGRect operators; Foundation provides them on Linux
#endif

/// The part of a still screen image shown while zoomed. All values are in points
/// of the unzoomed screen, so drawings keep their place when the view pans or zooms.
public struct ZoomViewport: Equatable {
    public static let minScale: Double = 1
    public static let maxScale: Double = 8

    public let size: CGSize
    public private(set) var scale: Double
    /// Corner of the visible part nearest (0, 0).
    public private(set) var origin: CGPoint = .zero

    public init(size: CGSize, scale: Double, cursor: CGPoint) {
        self.size = size
        self.scale = Self.clampScale(scale)
        pan(toCursor: cursor)
    }

    public static func clampScale(_ s: Double) -> Double {
        s.isFinite ? min(max(s, minScale), maxScale) : minScale
    }

    public var visible: CGRect {
        CGRect(x: origin.x, y: origin.y, width: size.width / scale, height: size.height / scale)
    }

    /// `visible` as fractions of the image.
    public var unitRect: CGRect {
        guard size.width > 0, size.height > 0 else { return CGRect(x: 0, y: 0, width: 1, height: 1) }
        return CGRect(x: origin.x / size.width, y: origin.y / size.height, width: 1 / scale, height: 1 / scale)
    }

    /// Follows the mouse: the point under the cursor is the one that was there
    /// before zooming, so every edge of the screen can be reached.
    public mutating func pan(toCursor p: CGPoint) {
        origin = CGPoint(x: p.x * (1 - 1 / scale), y: p.y * (1 - 1 / scale))
        clampOrigin()
    }

    /// Changes the zoom while keeping the point under the cursor still.
    public mutating func zoom(to newScale: Double, around p: CGPoint) {
        let q = imagePoint(p)
        scale = Self.clampScale(newScale)
        origin = CGPoint(x: q.x - p.x / scale, y: q.y - p.y / scale)
        clampOrigin()
    }

    /// Screen position → position in the unzoomed image.
    public func imagePoint(_ p: CGPoint) -> CGPoint {
        CGPoint(x: origin.x + p.x / scale, y: origin.y + p.y / scale)
    }

    private mutating func clampOrigin() {
        origin.x = min(max(origin.x, 0), max(size.width - size.width / scale, 0))
        origin.y = min(max(origin.y, 0), max(size.height - size.height / scale, 0))
    }
}

public enum DrawTool: String, Codable, CaseIterable, Identifiable {
    case pen, highlighter, line, arrow, rectangle, ellipse
    public var id: String { rawValue }
    /// Freehand tools keep every point; shapes only their start and end.
    public var isFreehand: Bool { self == .pen || self == .highlighter }
}

public enum DrawColor: String, Codable, CaseIterable, Identifiable {
    case red, green, blue, yellow, orange, pink
    public var id: String { rawValue }
    public var hex: String {
        switch self {
        case .red: return "#FF3B30"
        case .green: return "#34C759"
        case .blue: return "#0A84FF"
        case .yellow: return "#FFD60A"
        case .orange: return "#FF9500"
        case .pink: return "#FF2D92"
        }
    }
    /// The key that selects it while drawing.
    public var key: Character { rawValue.first! }
    public static func forKey(_ c: Character) -> DrawColor? { allCases.first { $0.key == c } }
}

public struct DrawStroke: Equatable {
    public let tool: DrawTool
    public let color: DrawColor
    public let width: Double
    public private(set) var points: [CGPoint]

    /// Freehand points closer than this add nothing visible.
    static let minSpacing: Double = 0.5
    /// Bounds memory if a stroke is left running.
    public static let maxPoints = 20_000

    public init(tool: DrawTool, color: DrawColor, width: Double, start: CGPoint) {
        self.tool = tool
        self.color = color
        self.width = width
        points = [start]
    }

    public mutating func extend(to p: CGPoint) {
        guard tool.isFreehand else {
            points = [points[0], p]
            return
        }
        let l = points[points.count - 1]
        guard points.count < Self.maxPoints, hypot(p.x - l.x, p.y - l.y) >= Self.minSpacing else { return }
        points.append(p)
    }

    /// A shape with no size is a stray click. A freehand click is a dot.
    public var isVisible: Bool {
        if tool.isFreehand { return true }
        guard points.count == 2 else { return false }
        return hypot(points[1].x - points[0].x, points[1].y - points[0].y) >= 2
    }

    /// Rectangle spanned by the first and last point, whichever way it was dragged.
    public var box: CGRect {
        let a = points[0], b = points[points.count - 1]
        return CGRect(x: min(a.x, b.x), y: min(a.y, b.y), width: abs(a.x - b.x), height: abs(a.y - b.y))
    }

    /// The two barb ends of an arrow pointing at the last point.
    public var arrowBarbs: (CGPoint, CGPoint)? {
        guard tool == .arrow, isVisible else { return nil }
        let a = points[0], tip = points[1]
        let length = hypot(tip.x - a.x, tip.y - a.y)
        let barb = min(max(width * 4, 10), length)
        let back = atan2(a.y - tip.y, a.x - tip.x)
        func end(_ turn: Double) -> CGPoint {
            CGPoint(x: tip.x + barb * cos(back + turn), y: tip.y + barb * sin(back + turn))
        }
        return (end(.pi / 7), end(-.pi / 7))
    }
}

/// Finished strokes plus the one being drawn.
public struct Drawing: Equatable {
    public private(set) var strokes: [DrawStroke] = []
    public private(set) var current: DrawStroke?

    public init() {}

    public var isEmpty: Bool { strokes.isEmpty && current == nil }

    public mutating func begin(_ s: DrawStroke) { end(); current = s }
    public mutating func extend(to p: CGPoint) { current?.extend(to: p) }
    public mutating func end() {
        if let c = current, c.isVisible { strokes.append(c) }
        current = nil
    }
    /// Cancels the stroke in progress, or removes the last finished one.
    public mutating func undo() {
        if current != nil { current = nil } else { _ = strokes.popLast() }
    }
    public mutating func clear() { strokes.removeAll(); current = nil }
}
