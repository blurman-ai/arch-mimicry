import com.github.derickfelix.bankapplication.database.BankAppTemplate;
import com.github.derickfelix.bankapplication.models.Customer;
import com.github.derickfelix.bankapplication.models.User;
import com.github.derickfelix.bankapplication.repositories.impl.CustomerRepositoryImpl;
import com.github.derickfelix.bankapplication.repositories.impl.UserRepositoryImpl;
import com.github.derickfelix.bankapplication.utilities.FileUtility;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Arrays;
import java.util.List;
import java.util.Optional;

public class BankappBaselineEquivalence {
    private static void check(boolean condition, String message) {
        if (!condition) {
            throw new AssertionError(message);
        }
    }

    public static void main(String[] args) {
        try {
            BankAppTemplate template = new BankAppTemplate();
            template.update("DROP ALL OBJECTS", null);
            template.update("create table customers (id identity, name varchar, address varchar, account_number varchar, account_type varchar)", null);
            template.update("create table users (id identity, name varchar, username varchar unique, password varbinary(32), role varchar)", null);

            UserRepositoryImpl users = new UserRepositoryImpl();
            User user = new User();
            user.setName("Baseline User");
            user.setUsername("baseline_user");
            user.setPassword("baseline_pass");
            user.setRole("Standard");
            users.save(user);
            check(users.findByUsernameAndPassword("baseline_user", "baseline_pass").isPresent(),
                    "user login by username/password");
            check(!users.findByUsernameAndPassword("baseline_user", "wrong").isPresent(),
                    "wrong user password must not match");
            check(users.findByUsername("baseline_user").isPresent(), "findByUsername");

            CustomerRepositoryImpl customers = new CustomerRepositoryImpl();
            Customer customer = new Customer();
            customer.setName("Baseline Customer");
            customer.setAddress("1 Test Street");
            customer.setAccountNumber("BASE-001");
            customer.setAccountType("Savings");
            customers.save(customer);
            Optional<Customer> byAccount = customers.findByAccountNumber("BASE-001");
            check(byAccount.isPresent(), "customer insert/findByAccountNumber");
            check(byAccount.get().getName().equals("Baseline Customer"), "customer name roundtrip");
            check(customers.search("baseline").size() == 1, "customer search");
            List<Customer> all = customers.findAll();
            check(all.size() == 1, "customer findAll");
            Optional<Customer> deleted = customers.deleteById(all.get(0).getId());
            check(deleted.isPresent() && customers.findAll().isEmpty(), "customer deleteById");

            Path out = Files.createTempFile("bankapp-baseline-", ".txt");
            FileUtility.write(Arrays.asList("first;line", "second;line"), out.toString());
            String content = new String(Files.readAllBytes(out), "UTF-8");
            check(content.contains("first;line") && content.contains("second;line"),
                    "FileUtility.write");
            System.out.println("BASELINE_OK");
            System.exit(0);
        } catch (Throwable error) {
            error.printStackTrace();
            System.exit(1);
        }
    }
}
