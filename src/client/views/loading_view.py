import threading
import traceback
from typing import Any, Callable

import arcade

from src.client.interfaces.loading import LoadingTask
from src.client.ui.components.shared.loading_status_panel import LoadingStatusPanel
from src.client.ui.core.composer import UIComposer
from src.client.ui.core.theme import GAMETHEME


class LoadingView(arcade.View):
    def __init__(self, 
                 task: LoadingTask, 
                 on_success: Callable[[Any], arcade.View],
                 on_failure: Callable[[Exception], None] | None = None, *,
                 on_return: Callable[[], None] | None = None):
        
        super().__init__()
        self.task = task
        self.on_success = on_success
        self.on_failure = on_failure
        self.on_return = on_return
        
        self.ui = UIComposer(GAMETHEME)
        self.status_panel = LoadingStatusPanel()
        
        # Threading Logic
        self.thread = threading.Thread(target=self._worker, daemon=True)
        self._worker_started = False
        self.is_finished = False
        self.result = None
        self.error = None

        self._finalizing_frame_rendered = False 
        self._failure_reported = False
        self._completion_started = False
        self._active = False

    def on_show_view(self):
        self._active = True
        # We use a transparent/dark bg so it looks nice if the renderer is missing
        self.window.background_color = (10, 10, 10, 255)
        if not self._worker_started:
            self.thread.start()
            self._worker_started = True

    def on_hide_view(self):
        self._active = False
        if not self._completion_started:
            cancel = getattr(self.task, "cancel", None)
            if callable(cancel):
                cancel()

    def _worker(self):
        try:
            self.result = self.task.run()
        except Exception as e:
            self.error = e
        finally:
            self.is_finished = True

    def on_update(self, delta_time: float):
        if not self._active:
            return
        self.window.imgui.update_time(delta_time)

        # If thread is done...
        if self.is_finished:
            if self.error:
                if not self._failure_reported:
                    self._failure_reported = True
                    if self.on_failure:
                        self.on_failure(self.error)
                    # Keep a failed load inspectable and recoverable. Raising in
                    # Arcade's update callback previously terminated the client.
                return
            else:
                # Delay switching by 1 frame to allow "100%" text to render
                if not self._finalizing_frame_rendered:
                    self.task.status_text = "Finalizing Graphics..."
                    self.task.progress = 1.0
                    self._finalizing_frame_rendered = True
                    return 

                # Switch Views
                if self._completion_started:
                    return
                self._completion_started = True
                try:
                    next_view = self.on_success(self.result)
                    if next_view:
                        self.window.show_view(next_view)
                except Exception as error:
                    # View construction can fail after background loading succeeded;
                    # keep the error screen available instead of crashing the client.
                    traceback.print_exc()
                    self.error = error
                    cancel = getattr(self.task, "cancel", None)
                    if callable(cancel):
                        cancel()
                    return

    def on_resize(self, width: int, height: int):
        self.window.imgui.resize(width, height)

    def on_draw(self):
        self.clear()

        # 1. Render Background Globe (If available)
        # This keeps the visualization consistent during transition
        if hasattr(self.window, "shared_renderer") and self.window.shared_renderer:
            # CRITICAL: Reset OpenGL state
            ctx = self.window.ctx
            ctx.scissor = None
            ctx.viewport = (0, 0, *self.window.get_size())
            ctx.enable_only(ctx.DEPTH_TEST, ctx.BLEND)
            
            # Draw the globe (reuses existing camera position)
            self.window.shared_renderer.draw()

        self.window.use()

        # 2. Start ImGui after 3D drawing so the progress UI is guaranteed on top.
        self.window.imgui.new_frame()
        self.ui.setup_frame()

        self.status_panel.render(
            self.ui,
            self.task,
            self.error,
            self.window.get_size(),
            on_return=self.on_return or self.window.setup,
            return_label="GO BACK" if self.on_return else "RETURN TO START",
        )

        self.window.imgui.render()
