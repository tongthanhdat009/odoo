import { registry } from "@web/core/registry";
import { Interaction } from "@web/public/interaction";

class HeroVideo extends Interaction {
    static selector = ".jadt-landing .jl-studio video";

    start() {
        const video = this.el;
        const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
        let inView = false;
        const syncPlayback = () => {
            if (!inView || document.hidden || motion.matches || navigator.connection?.saveData) {
                video.pause();
                return;
            }
            video.play().catch(() => {
                // The poster stays visible if the browser blocks autoplay.
            });
        };
        video.muted = true;
        this.addListener(motion, "change", syncPlayback);
        this.addListener(document, "visibilitychange", syncPlayback);
        const observer = new IntersectionObserver((entries) => {
            inView = entries.at(-1).isIntersecting;
            syncPlayback();
        });
        observer.observe(video);
        this.registerCleanup(() => {
            observer.disconnect();
            video.pause();
        });
    }
}

registry.category("public.interactions").add("jadt_landing.hero_video", HeroVideo);
