import SwiftUI

#if os(iOS)
import UIKit

/// Hides the app behind a plain cover while its scene is not active, so the
/// app-switcher snapshot never shows a passport, a scanned document or a
/// passphrase.
///
/// A window above everything, not an overlay on the root view: sheets and
/// full-screen covers (the scanner, Move My Data, the people picker) are
/// presented above the root view, and an overlay there would leave them
/// visible. Only while inactive or in the background, so screenshots of the
/// running app are unaffected.
private struct PrivacyCoverModifier: ViewModifier {
    @Environment(\.scenePhase) private var scenePhase
    @State private var scene: WindowSceneBox = WindowSceneBox()

    func body(content: Content) -> some View {
        content
            .background(WindowSceneReader(box: scene))
            .onChange(of: scenePhase) { _, phase in
                if phase == .active {
                    scene.hideCover()
                } else {
                    scene.showCover()
                }
            }
    }
}

@MainActor
private final class WindowSceneBox {
    weak var scene: UIWindowScene?
    private var cover: UIWindow?

    func showCover() {
        guard cover == nil, let scene else { return }
        let window = UIWindow(windowScene: scene)
        window.windowLevel = .alert + 1
        let host = UIHostingController(rootView: PrivacyCoverView())
        host.view.backgroundColor = .systemBackground
        window.rootViewController = host
        window.isHidden = false
        cover = window
    }

    func hideCover() {
        cover?.isHidden = true
        cover = nil
    }
}

/// Finds the window scene the view lives in.
private struct WindowSceneReader: UIViewRepresentable {
    let box: WindowSceneBox

    func makeUIView(context: Context) -> SceneTrackingView {
        let view = SceneTrackingView()
        view.box = box
        return view
    }

    func updateUIView(_ view: SceneTrackingView, context: Context) {
        view.box = box
    }

    final class SceneTrackingView: UIView {
        var box: WindowSceneBox?

        override func didMoveToWindow() {
            super.didMoveToWindow()
            if let scene = window?.windowScene { box?.scene = scene }
        }
    }
}

private struct PrivacyCoverView: View {
    var body: some View {
        ZStack {
            Color(.systemBackground).ignoresSafeArea()
            Image(systemName: "airplane")
                .font(.system(size: 56, weight: .light))
                .foregroundStyle(.secondary)
                .accessibilityHidden(true)
        }
    }
}
#endif

extension View {
    /// Covers the scene while it is not active (iOS). No-op on macOS.
    func privacyCoverWhenInactive() -> some View {
        #if os(iOS)
        modifier(PrivacyCoverModifier())
        #else
        self
        #endif
    }
}
