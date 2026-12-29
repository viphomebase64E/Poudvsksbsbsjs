package kz.inurasi.contrastport.core;

/**
 * Ойын ядросының интерфейсі. Нақты рекомпиляцияланған runtime осы интерфейсті
 * жүзеге асырады. Қазіргі құрастыруда ол жоқ, сондықтан NotConnected қолданылады.
 */
public interface GameRuntime {

    /** Ядро ойынды іске қосуға дайын ба. */
    boolean isReady();

    /** Пайдаланушыға көрсетілетін күй мәтіні. */
    String statusText();

    /** Ядро қосылмаған кездегі әдепкі іске асыру. */
    final class NotConnected implements GameRuntime {
        @Override
        public boolean isReady() {
            return false;
        }

        @Override
        public String statusText() {
            return "Ойын ядросы қосылмаған: бұл құрастыруда runtime жоқ";
        }
    }
}
