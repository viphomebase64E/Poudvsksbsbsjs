import kz.inurasi.contrastport.core.EdatDecryptor;
public class TestRap {
    public static void main(String[] args) {
        String rap = "D9CF42D8E7F824C4730304BA54F095DE";
        byte[] kl = EdatDecryptor.rapToKlicensee(rap);
        System.out.print("derived: ");
        if (kl == null) System.out.println("null");
        else for (byte b : kl) System.out.printf("%02X", b);
        System.out.println();
        System.out.println("expected: 5AAFEA5DC982A67C2F5ABA095E91587F");
    }
}
