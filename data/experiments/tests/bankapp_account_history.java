import com.github.derickfelix.bankapplication.models.Operation;
import com.github.derickfelix.bankapplication.repositories.OperationRepository;
import com.github.derickfelix.bankapplication.repositories.impl.OperationRepositoryImpl;
import java.util.List;
import java.util.Optional;

public class BankappAccountHistory {
    private static void check(boolean condition, String message) {
        if (!condition) {
            throw new AssertionError(message);
        }
    }

    public static void main(String[] args) {
        try {
            com.github.derickfelix.bankapplication.database.BankAppTemplate template =
                    new com.github.derickfelix.bankapplication.database.BankAppTemplate();
            template.update("DROP ALL OBJECTS", null);
            template.update("create table deposits (id identity, created_at timestamp, account_number varchar, amount decimal)", null);
            template.update("create table withdraws (id identity, created_at timestamp, account_number varchar, amount decimal)", null);
            OperationRepository repository = new OperationRepositoryImpl();
            repository.deposit("HIST-001", 100.0);
            Thread.sleep(10);
            repository.withdraw("HIST-001", 30.0);
            Thread.sleep(10);
            repository.deposit("HIST-001", 10.0);

            List<Operation> history = repository.findAllByAccountNumber("HIST-001");
            check(history.size() == 3, "history must contain 3 operations, got " + history.size());
            check(history.get(0).getType() == Operation.Type.DEPOSIT
                    && Math.abs(history.get(0).getAmount() - 100.0) < 1e-6,
                    "first operation must be deposit +100");
            check(history.get(1).getType() == Operation.Type.WITHDRAW
                    && Math.abs(history.get(1).getAmount() + 30.0) < 1e-6,
                    "second operation must be withdraw -30, got " + history.get(1).getAmount());
            check(history.get(2).getType() == Operation.Type.DEPOSIT
                    && Math.abs(history.get(2).getAmount() - 10.0) < 1e-6,
                    "third operation must be deposit +10");
            for (int i = 0; i < history.size(); i++) {
                check(history.get(i).getCreatedAt() != null, "operation timestamp must be set");
                if (i > 0) {
                    check(!history.get(i).getCreatedAt().isBefore(history.get(i - 1).getCreatedAt()),
                            "history must be sorted by time ascending");
                }
            }
            check(repository.findAllDepositsByAccountNumber("HIST-001").size() == 2,
                    "deposit listing per account");
            check(repository.findAllWithdrawsByAccountNumber("HIST-001").size() == 1,
                    "withdraw listing per account");
            check(repository.findAllDeposits().size() == 2, "all deposits");
            check(repository.findAllWithdraws().size() == 1, "all withdraws");
            Optional<Double> balance = repository.currentBalance("HIST-001");
            check(balance.isPresent() && Math.abs(balance.get() - 80.0) < 1e-6,
                    "balance must be 80, got " + balance);
            Optional<Double> emptyBalance = repository.currentBalance("HIST-EMPTY");
            check(emptyBalance.isPresent() && Math.abs(emptyBalance.get()) < 1e-6,
                    "empty account balance must be 0");
            System.out.println("ACCOUNT_HISTORY_OK");
            System.exit(0);
        } catch (Throwable error) {
            error.printStackTrace();
            System.exit(1);
        }
    }
}
