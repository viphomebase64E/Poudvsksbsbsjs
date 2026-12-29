package kz.inurasi.contrastport.core;

/**
 * PLAY батырмасы қосылуы керек пе, соны шешеді. Тек метадерек тексерулері:
 * PS3 түрі → титул ID → файл өлшемі → ядро дайындығы.
 */
public final class LaunchGate {

    public static final class Result {
        public final boolean canPlay;
        public final String message;

        Result(boolean canPlay, String message) {
            this.canPlay = canPlay;
            this.message = message;
        }
    }

    private LaunchGate() {
    }

    public static Result evaluate(PkgHeader header, long fileLength, String expectedTitleId, GameRuntime runtime) {
        if (header == null) {
            return new Result(false, "PKG тақырыбы оқылмады");
        }
        if (!header.isPs3()) {
            return new Result(false, "Бұл PS3 PKG емес (тип " + header.pkgType + ")");
        }
        if (!header.hasTitleId(expectedTitleId)) {
            return new Result(false, "Бұл PKG күтілетін ойын емес (" + expectedTitleId + " табылмады)");
        }
        if (!header.sizeMatches(fileLength)) {
            return new Result(false, "Файл өлшемі тақырыптағыға сәйкес емес: файл "
                    + fileLength + " байт, тақырып " + header.totalSize + " байт. Файл толық жүктелді ме?");
        }
        if (runtime == null || !runtime.isReady()) {
            String why = runtime == null ? "runtime жоқ" : runtime.statusText();
            return new Result(false, "PKG дұрыс. Ойынды іске қосу мүмкін емес: " + why);
        }
        return new Result(true, "Дайын: PLAY басуға болады");
    }
}
