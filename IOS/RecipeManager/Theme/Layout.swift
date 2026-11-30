import SwiftUI

/// Widths for the iPad (regular width) layouts. On iPhone every screen is narrower than these, so they change nothing.
enum ReadableWidth {
    /// The widest a column of reading text, a list or a form gets: the rest of a wide screen becomes margin.
    static let column: CGFloat = 760
    /// The widest a lone button (Start cooking, Plan a meal, Sign in) or a status pill gets.
    static let action: CGFloat = 560
}

extension View {
    /// Keeps a VerticalScroll page's content to a centred column at most `width` wide (grids stay full width: don't use it on them).
    func readableColumn(_ width: CGFloat = ReadableWidth.column) -> some View {
        frame(maxWidth: width).frame(maxWidth: .infinity)
    }

    /// The same for a List or Form: widens its side margins so the rows stay at most `width` wide, centred.
    func readableListMargins(_ width: CGFloat = ReadableWidth.column) -> some View {
        modifier(ReadableListMargins(width: width))
    }
}

private struct ReadableListMargins: ViewModifier {
    let width: CGFloat
    @State private var containerWidth: CGFloat = 0

    func body(content: Content) -> some View {
        let extra = (containerWidth - width) / 2
        // Only once the screen is wider than the column: the system's own list margins stay untouched on iPhone.
        Group {
            if extra > Spacing.screen { content.contentMargins(.horizontal, extra, for: .scrollContent) } else { content }
        }
        .onGeometryChange(for: CGFloat.self) { $0.size.width } action: { containerWidth = $0 }
    }
}

/// "iPad" or "iPhone", for the few messages that name the device ("recognised on this iPad").
enum DeviceName {
    @MainActor static var current: String { UIDevice.current.userInterfaceIdiom == .pad ? "iPad" : "iPhone" }
}
