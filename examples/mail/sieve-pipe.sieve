# Sieve (extension « vnd.dovecot.pipe », Dovecot Pigeonhole) : envoie une copie du message à `todo inbox mail`.
# Le script doit être déclaré dans sieve_pipe_bin_dir ; voir examples/mail/todo-inbox-mail.sh.
require ["vnd.dovecot.pipe", "copy", "envelope", "subaddress"];

if envelope :detail "to" "todo" {
    pipe :copy "todo-inbox-mail";
}
